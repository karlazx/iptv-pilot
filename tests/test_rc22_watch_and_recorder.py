from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from iptv_pilot.recorder import main as recorder_main
from iptv_pilot.recorder.partials import report_source
from iptv_pilot.sources import resolver
from iptv_pilot.watch.capture import capture_plans
from iptv_pilot.watch.rules import conflict
from iptv_pilot.watch.settings import Storage


class _FakeCollection:
    def __init__(self, docs=None):
        self.docs = list(docs or [])

    def find(self, query=None, projection=None):
        matched = [d for d in self.docs if self._match(d, query or {})]

        class _Cursor(list):
            def sort(self, field, direction=1):
                if isinstance(field, list):
                    field, direction = field[0]
                return _Cursor(sorted(self, key=lambda x: x.get(field) or "", reverse=direction < 0))

            def limit(self, n):
                return _Cursor(self[:n])

        return _Cursor(matched)

    def find_one(self, query=None, projection=None, sort=None):
        rows = list(self.find(query))
        return rows[0] if rows else None

    def update_one(self, query, update, upsert=False):
        doc = self.find_one(query)
        upserted_id = None
        if doc is None:
            if not upsert:
                return SimpleNamespace(matched_count=0, upserted_id=None)
            doc = dict(query)
            if "$setOnInsert" in update:
                doc.update(update["$setOnInsert"])
            self.docs.append(doc)
            upserted_id = doc.get("_id", "inserted")
        if isinstance(update, list):
            for stage in update:
                if "$set" in stage:
                    for k, v in stage["$set"].items():
                        doc[k] = "completed" if k == "status" and isinstance(v, dict) else v
            return SimpleNamespace(matched_count=1, upserted_id=upserted_id)
        if "$set" in update:
            doc.update(update["$set"])
        if "$inc" in update:
            for k, v in update["$inc"].items():
                doc[k] = doc.get(k, 0) + v
        return SimpleNamespace(matched_count=1, upserted_id=upserted_id)

    @staticmethod
    def _match(doc, query):
        for k, v in query.items():
            if k in ("$or", "$and", "$expr"):
                return False
            if isinstance(v, dict):
                if "$ne" in v and doc.get(k) == v["$ne"]:
                    return False
                if "$in" in v and doc.get(k) not in v["$in"]:
                    return False
            elif doc.get(k) != v:
                return False
        return True


def _watch_rule(name: str, channel_id: str, time_str: str = "10:00", language: str = "zh", enabled: bool = True):
    return {
        "_id": name,
        "name": name,
        "channel_id": channel_id,
        "language": language,
        "enabled": enabled,
        "match_since": datetime(2026, 1, 1, tzinfo=UTC),
        "time_rule": {
            "weekdays": [0, 1, 2, 3, 4, 5, 6],
            "time": time_str,
            "duration_sec": 3600,
            "timezone": "Asia/Shanghai",
        },
    }


def test_storage_defaults_to_two_concurrent_channels():
    assert Storage().max_concurrent_channels == 2


def test_multi_channel_conflict_respects_concurrency_limit():
    now = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
    r1 = _watch_rule("r1", "CCTV-13", "10:00")
    r2 = _watch_rule("r2", "CCTV-2", "10:00")
    r3 = _watch_rule("r3", "CCTV-1", "10:00")

    # Limit=1 rejects 2nd overlapping channel.
    assert conflict(r2, [r1], now, max_concurrent=1) is r1
    # Limit=2 allows 2nd overlapping channel, rejects 3rd.
    assert conflict(r2, [r1], now, max_concurrent=2) is None
    assert conflict(r3, [r1, r2], now, max_concurrent=2) is not None
    # Limit=3 allows 3rd overlapping channel.
    assert conflict(r3, [r1, r2], now, max_concurrent=3) is None
    # Same channel with different language is always rejected.
    r1_en = _watch_rule("r1_en", "CCTV-13", "10:00", language="en")
    assert conflict(r1_en, [r1], now, max_concurrent=3) is r1


def test_capture_plans_returns_multiple_independent_channels():
    now = datetime(2026, 12, 1, 2, 30, tzinfo=UTC)  # 10:30 Asia/Shanghai
    db = SimpleNamespace(
        settings=_FakeCollection([{"_id": "watch_storage", "value": {"max_concurrent_channels": 3}}]),
        watch_rules=_FakeCollection([
            _watch_rule("r1", "CCTV-13", "10:00"),
            _watch_rule("r2", "CCTV-2", "10:00"),
            _watch_rule("r3", "CCTV-1", "10:00"),
            _watch_rule("r4", "CCTV-4", "10:00"),
        ]),
        runtime_control=_FakeCollection([]),
        recordings=_FakeCollection([]),
        live_chunks=_FakeCollection([]),
    )
    plans = capture_plans(db, now)
    assert [(p.state, p.channel_id) for p in plans] == [
        ("independent", "CCTV-13"),
        ("independent", "CCTV-2"),
        ("independent", "CCTV-1"),
    ]


def test_early_exit_cooldown_demotes_flaky_primary_source():
    db = SimpleNamespace(
        source_recording_events=_FakeCollection([]),
        sources=_FakeCollection([
            {"source_id": "s1", "channel_id": "CCTV-1", "url": "http://bad", "enabled": True, "priority": 0},
            {"source_id": "s2", "channel_id": "CCTV-1", "url": "http://good", "enabled": True, "priority": 1},
        ]),
    )
    channel = {"channel_id": "CCTV-1", "active_source_id": "s1", "source_policy": "locked_primary"}
    # Before cooldown, s1 is selected.
    assert resolver.resolve_recording_source(db, channel)["source_id"] == "s1"

    # Two early-exit failures put s1 into cooldown.
    report_source(db, {"_id": "rec1", "claim_id": "c1", "source_id": "s1"}, success=False)
    report_source(db, {"_id": "rec2", "claim_id": "c2", "source_id": "s1"}, success=False)
    s1 = db.sources.find_one({"source_id": "s1"})
    assert s1["early_exit_cooldown_until"] is not None

    # Resolver now skips s1 in favor of healthy s2.
    assert resolver.resolve_recording_source(db, channel)["source_id"] == "s2"

    # Manual policy still respects explicit pin.
    manual_ch = {"channel_id": "CCTV-1", "preferred_source_id": "s1", "active_source_id": "s1", "source_policy": "manual"}
    assert resolver.resolve_recording_source(db, manual_ch)["source_id"] == "s1"


def test_mark_partial_if_late_preserves_first_capture_time():
    sched_start = datetime(2026, 12, 1, 11, 0, 0, tzinfo=UTC)
    first_start = datetime(2026, 12, 1, 11, 0, 2, tzinfo=UTC)
    retry_now = datetime(2026, 12, 1, 11, 40, 0, tzinfo=UTC)
    rec = {
        "_id": "r1",
        "claim_id": "c1",
        "scheduled_start": sched_start,
        "start_time": sched_start,
        "first_capture_started_at": first_start,
        "recording_parts": [{"started_at": first_start}],
    }
    db = SimpleNamespace(recordings=_FakeCollection([rec]))
    recorder_main._mark_partial_if_late(db, rec, retry_now, "c1")
    assert rec["schedule_late_seconds"] == 2
    assert rec["missing_head_seconds"] == 2
    assert rec["partial"] is True


def test_process_recording_switches_source_in_place(tmp_path, monkeypatch):
    now = datetime.now(UTC)
    rec = {
        "_id": "rec_inplace",
        "claim_id": "claim1234",
        "channel_id": "CCTV-1",
        "program_title": "TestShow",
        "start_time": now,
        "scheduled_start": now,
        "scheduled_end": now + timedelta(minutes=30),
        "end_time": now + timedelta(minutes=30),
        "asr_enabled": False,
        "source_id": "s1",
        "source_url": "http://s1",
        "source_kind": "udpxy",
    }
    db = SimpleNamespace(
        settings=_FakeCollection([]),
        subscriptions=_FakeCollection([]),
        channels=_FakeCollection([{"channel_id": "CCTV-1", "enabled": True}]),
        sources=_FakeCollection([
            {"source_id": "s1", "channel_id": "CCTV-1", "url": "http://s1", "enabled": True, "priority": 0},
            {"source_id": "s2", "channel_id": "CCTV-1", "url": "http://s2", "enabled": True, "priority": 1},
        ]),
        recordings=_FakeCollection([rec]),
        source_recording_events=_FakeCollection([]),
    )

    monkeypatch.setattr(recorder_main, "RECORDING_ROOT", tmp_path)
    monkeypatch.setattr(recorder_main, "IN_PLACE_RETRY_DELAY", 0)
    monkeypatch.setattr(recorder_main, "IN_PLACE_SWITCH_DELAY", 0)
    monkeypatch.setenv("RECORDINGS_ROOT", str(tmp_path))
    monkeypatch.setenv("RECORDING_SOURCE_RETRIES", "0")
    monkeypatch.setenv("RECORDING_MIN_BYTES", "10")

    called_urls = []

    def fake_capture(url, output_path, scheduled_end, on_partial=None):
        called_urls.append(url)
        if url == "http://s1":
            raise RuntimeError("recording ended early: captured 10.0s of 1800s")
        output_path.write_bytes(b"0" * 64)
        return "ffmpeg"

    monkeypatch.setattr(recorder_main, "capture_stream", fake_capture)
    monkeypatch.setattr(recorder_main, "probe_media_duration", lambda path: 1790.0)

    recorder_main.process_recording(db, rec)
    assert called_urls == ["http://s1", "http://s2"]
    assert rec["source_id"] == "s2"
    assert rec["source_switches"] == 1
    saved = db.recordings.find_one({"_id": "rec_inplace"})
    assert saved["status"] == "completed"
