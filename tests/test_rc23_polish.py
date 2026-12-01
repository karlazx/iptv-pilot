from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from iptv_pilot.scheduler.planning import _merge_overlapping_planned, find_duplicate_subscription
from iptv_pilot.watch.capture import capture_plans
from iptv_pilot.watch.evidence import reserve
from iptv_pilot.watch.settings import GIB, Storage


class _SessionCtx:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def with_transaction(self, fn):
        return fn(self)


class _FakeCol:
    def __init__(self, docs=None):
        self.docs = list(docs or [])

    def find(self, query=None, projection=None, session=None):
        matched = [d for d in self.docs if self._match(d, query or {})]

        class _Cursor(list):
            def sort(self, field, direction=1):
                return _Cursor(sorted(self, key=lambda x: str(x.get(field) or ""), reverse=direction < 0))

        return _Cursor(matched)

    def find_one(self, query=None, projection=None, sort=None, session=None):
        rows = list(self.find(query))
        return rows[0] if rows else None

    def update_one(self, query, update, upsert=False, session=None):
        doc = self.find_one(query)
        if doc is None:
            if not upsert:
                return SimpleNamespace(matched_count=0)
            doc = dict(query)
            self.docs.append(doc)
        if "$set" in update:
            for k, v in update["$set"].items():
                if "." in k:
                    head, tail = k.split(".", 1)
                    doc.setdefault(head, {})[tail] = v
                else:
                    doc[k] = v
        return SimpleNamespace(matched_count=1)

    def aggregate(self, pipeline, session=None):
        return iter([{"_id": None, "saved": 0, "reserved": 0}])

    @staticmethod
    def _match(doc, query):
        for k, v in query.items():
            if k in ("$or", "$and", "$expr"):
                if k == "$or":
                    if not any(_FakeCol._match(doc, branch) for branch in v):
                        return False
                continue
            val = doc
            for part in k.split("."):
                val = val.get(part) if isinstance(val, dict) else None
            if isinstance(v, dict):
                if "$ne" in v and val == v["$ne"]:
                    return False
                if "$in" in v and val not in v["$in"]:
                    return False
            elif val != v:
                return False
        return True


def test_duplicate_keyword_and_overlapping_schedule_detection():
    now = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
    existing = [
        {"_id": "1", "name": "新闻联播", "match_type": "keyword", "channel_id": "CCTV-1", "keyword": "新闻联播", "enabled": True},
        {
            "_id": "2",
            "name": "群英会定时",
            "match_type": "channel_schedule",
            "channel_id": "天津卫视",
            "enabled": True,
            "time_rule": {"weekdays": [0, 1, 2, 3, 4, 5, 6], "time": "21:04", "duration_sec": 4800, "timezone": "Asia/Shanghai"},
        },
    ]

    dup_kw = {"match_type": "keyword", "channel_id": "CCTV-1", "keyword": " 新闻联播 ", "enabled": True}
    assert find_duplicate_subscription(dup_kw, existing, now)["_id"] == "1"

    other_ch_kw = {"match_type": "keyword", "channel_id": "CCTV-13", "keyword": "新闻联播", "enabled": True}
    assert find_duplicate_subscription(other_ch_kw, existing, now) is None

    overlap_sched = {
        "match_type": "channel_schedule",
        "channel_id": "天津卫视",
        "enabled": True,
        "time_rule": {"weekdays": [0, 1, 2, 3, 4, 5, 6], "time": "21:09", "duration_sec": 4440, "timezone": "Asia/Shanghai"},
    }
    assert find_duplicate_subscription(overlap_sched, existing, now)["_id"] == "2"

    disjoint_sched = {
        "match_type": "channel_schedule",
        "channel_id": "天津卫视",
        "enabled": True,
        "time_rule": {"weekdays": [0, 1, 2, 3, 4, 5, 6], "time": "10:00", "duration_sec": 3600, "timezone": "Asia/Shanghai"},
    }
    assert find_duplicate_subscription(disjoint_sched, existing, now) is None


def test_merge_overlapping_planned_collapses_near_duplicate_programmes():
    t1 = datetime(2026, 12, 1, 13, 4, tzinfo=UTC)
    t2 = datetime(2026, 12, 1, 13, 9, tzinfo=UTC)
    planned = {
        ("天津卫视", t1): {
            "channel_id": "天津卫视",
            "start_time": t1,
            "end_time": t1 + timedelta(minutes=80),
            "scheduled_start": t1 - timedelta(seconds=60),
            "scheduled_end": t1 + timedelta(minutes=81),
            "subscription_ids": ["sub1"],
        },
        ("天津卫视", t2): {
            "channel_id": "天津卫视",
            "start_time": t2,
            "end_time": t2 + timedelta(minutes=74),
            "scheduled_start": t2 - timedelta(seconds=60),
            "scheduled_end": t2 + timedelta(minutes=75),
            "subscription_ids": ["sub2"],
        },
    }
    due = {("天津卫视", t1), ("天津卫视", t2)}
    _merge_overlapping_planned(planned, due)
    assert len(planned) == 1
    merged = planned[("天津卫视", t1)]
    assert set(merged["subscription_ids"]) == {"sub1", "sub2"}
    assert due == {("天津卫视", t1)}


def test_second_watch_event_in_same_scope_still_gets_screenshots():
    first_event = {
        "_id": "e1",
        "evidence_scope": "scope-1",
        "screenshots": 2,
        "evidence": {"state": "available", "screenshots": [{"relative_path": "a.jpg"}, {"relative_path": "b.jpg"}], "slots": 0},
    }
    second_event = {
        "_id": "e2",
        "evidence_scope": "scope-1",
        "screenshots": 2,
        "evidence": {"state": "saving", "token": "tok2"},
    }
    db = SimpleNamespace(
        client=SimpleNamespace(start_session=lambda: _SessionCtx()),
        watch_runtime=_FakeCol([{"_id": "evidence", "version": 1}]),
        watch_events=_FakeCol([first_event, second_event]),
    )
    slots = reserve(db, second_event, Storage(), clip_bytes=1024 * 1024, disk_free=20 * GIB)
    assert slots == 2


def test_pause_on_other_recording_toggle():
    now = datetime(2026, 12, 1, 2, 30, tzinfo=UTC)  # 10:30 Asia/Shanghai
    rule = {
        "_id": "r1",
        "name": "新闻关注",
        "channel_id": "CCTV-13",
        "language": "zh",
        "enabled": True,
        "match_since": datetime(2026, 1, 1, tzinfo=UTC),
        "time_rule": {"weekdays": [0, 1, 2, 3, 4, 5, 6], "time": "10:00", "duration_sec": 3600, "timezone": "Asia/Shanghai"},
    }
    other_rec = {"_id": "rec1", "channel_id": "CCTV-1", "status": "recording"}

    db_pause = SimpleNamespace(
        settings=_FakeCol([{"_id": "watch_storage", "value": {"max_concurrent_channels": 3, "pause_on_other_recording": True}}]),
        watch_rules=_FakeCol([rule]),
        runtime_control=_FakeCol([]),
        recordings=_FakeCol([other_rec]),
        live_chunks=_FakeCol([]),
    )
    assert capture_plans(db_pause, now)[0].state == "paused_recording_priority"

    db_coexist = SimpleNamespace(
        settings=_FakeCol([{"_id": "watch_storage", "value": {"max_concurrent_channels": 3, "pause_on_other_recording": False}}]),
        watch_rules=_FakeCol([rule]),
        runtime_control=_FakeCol([]),
        recordings=_FakeCol([other_rec]),
        live_chunks=_FakeCol([]),
    )
    assert capture_plans(db_coexist, now)[0].state == "independent"
