"""Iteration 15 (rc.38): Watch 2.0 enrichment, triage fail-open, escalation and
rich flash-brief email.  All fixtures are synthetic.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from bson import ObjectId

from iptv_pilot.watch import delivery, enrichment, escalation
from iptv_pilot.watch.rules import Rule
from tests.test_rc29_multipart_encode import FakeCollection, _matches


class Collection(FakeCollection):
    """FakeCollection plus session kwargs, insert_one and count_documents."""

    def update_one(self, query, update, upsert=False, **_kwargs):
        res = super().update_one(query, update, upsert=upsert)
        if isinstance(update, dict) and "$set" in update:
            # Propagate dotted keys (e.g., "enrichment.state") into nested dicts like MongoDB.
            for dotted, val in list(update["$set"].items()):
                if "." in dotted:
                    head, tail = dotted.split(".", 1)
                    for r in self.rows:
                        if r.get(dotted) == val and isinstance(r.get(head), dict):
                            r[head][tail] = val
        return res

    def update_many(self, query, update, **_kwargs):
        return super().update_many(query, update)

    def insert_one(self, document, **_kwargs):
        row = dict(document)
        row.setdefault("_id", ObjectId())
        self.rows.append(row)
        return type("Result", (), {"inserted_id": row["_id"]})()

    def count_documents(self, query):
        return sum(1 for row in self.rows if _matches(row, query))


class Database:
    def __init__(self, **collections):
        for name in ("recordings", "settings", "watch_events", "watch_segments", "live_chunks",
                     "channels", "watch_rules", "watch_deliveries", "watch_delivery_days",
                     "watch_event_points", "epg_programs"):
            setattr(self, name, Collection(collections.get(name)))


NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


# --- rules model ---------------------------------------------------------------

def test_rule_watch_v2_defaults():
    base = {"name": "n", "channel_id": "c",
            "time_rule": {"weekdays": [0], "time": "19:00", "duration_sec": 3600}}
    rule = Rule.model_validate(base)
    assert rule.llm_triage is True and rule.filter_noise is True and rule.auto_catchup == "off"
    assert Rule.model_validate({**base, "auto_catchup": "relevant_only"}).auto_catchup == "relevant_only"


# --- EPG binding on store_hit shape (window logic) -----------------------------

def test_context_window_bounds():
    event = {"first_at": NOW, "pre_seconds": 30, "post_seconds": 60}
    lower, upper = enrichment.context_window(event)
    assert lower == NOW - timedelta(seconds=60) and upper == NOW + timedelta(seconds=60)
    wide = {"first_at": NOW, "pre_seconds": 300, "post_seconds": 300}
    lower, upper = enrichment.context_window(wide)
    assert (upper - lower) == timedelta(seconds=180)  # capped 90 each side


def test_collect_context_independent_and_recording():
    channel, epoch = "synthetic", "epoch-1"
    db = Database(
        watch_segments=[{
            "_id": "seg1", "channel_id": channel, "epoch": epoch, "asr_state": "done",
            "start_at": NOW - timedelta(seconds=120), "end_at": NOW + timedelta(seconds=30),
            "media_start": 5, "segments": [
                {"start": 5, "end": 20, "text": "开场广告"},          # t=-120..-105
                {"start": 115, "end": 125, "text": "提到人工智能"},     # t=-5..+5 inside window
            ],
        }],
    )
    event = {"channel_id": channel, "epoch": epoch, "first_at": NOW, "source": "independent",
             "pre_seconds": 30, "post_seconds": 60}
    segments, lower, upper = enrichment.collect_context(db, event, now=NOW)
    texts = [item["text"] for item in segments]
    assert texts == ["提到人工智能"]  # 广告段在窗口前界之外
    assert all(item["start"] >= lower - timedelta(seconds=1) for item in segments)

    rid = ObjectId()
    db2 = Database(
        recordings=[{"_id": rid, "timeline_origin": NOW - timedelta(seconds=60)}],
        live_chunks=[{
            "_id": "c1", "recording_id": rid, "epoch": epoch, "lane": "draft", "state": "done",
            "seq": 0, "segments": [{"start": 55, "end": 70, "text": "发布会现场"},
                                    {"start": 200, "end": 210, "text": "窗外内容"}],
        }],
    )
    event2 = {"channel_id": channel, "epoch": epoch, "first_at": NOW, "source": "recording",
              "recording_id": rid, "pre_seconds": 30, "post_seconds": 60}
    segments2, _l, _u = enrichment.collect_context(db2, event2, now=NOW)
    assert [item["text"] for item in segments2] == ["发布会现场"]


def test_join_context_orders_and_caps():
    items = [{"start": NOW + timedelta(seconds=offset * 10), "end": NOW, "text": f"句{offset}"}
             for offset in range(3)]
    text = enrichment.join_context(sorted(items, key=lambda x: x["start"]))
    assert text.index("句0") < text.index("句1") < text.index("句2")
    assert "T12:00:00+00:00" in text


# --- triage --------------------------------------------------------------------

class _BoomProvider:
    last_usage = None

    def complete_json(self, *args, **kwargs):
        raise RuntimeError("upstream timeout")


class _MockShapeProvider:
    last_usage = None

    def complete_json(self, *args, **kwargs):
        return {"mock": True}  # MockProvider output: no is_relevant -> fallback


class _GoodProvider:
    last_usage = {"calls": 1, "prompt_tokens": 512, "total_tokens": 700}

    def complete_json(self, system_prompt, payload, *, temperature=0.2):
        return {"is_relevant": True, "reason": "真实新闻", "headline": "AI 大会召开",
                "brief_points": ["发布新模型", "预算翻倍"], "category": "科技"}


class _NoiseProvider:
    last_usage = None

    def complete_json(self, system_prompt, payload, *, temperature=0.2):
        return {"is_relevant": False, "reason": "赞助商广告口播", "headline": "", "brief_points": []}


def _patch_provider(monkeypatch, provider):
    from iptv_pilot.llm import providers

    monkeypatch.setattr(providers, "create_provider", lambda database=None: provider)


def _event(**extra):
    base = {"_id": ObjectId(), "term": "人工智能", "text": "谈到人工智能", "channel_id": "synthetic",
            "first_at": NOW, "rule_ids": [], "source": "recording", "pre_seconds": 30, "post_seconds": 60}
    base.update(extra)
    return base


def test_triage_fail_open_on_error(monkeypatch):
    _patch_provider(monkeypatch, _BoomProvider())
    triage, rules = enrichment.triage_event(Database(), _event(), "语境", [{"llm_triage": True}])
    assert triage["state"] == "fallback" and "triage_error" in triage["reason"]


def test_triage_fail_open_on_mock_output(monkeypatch):
    _patch_provider(monkeypatch, _MockShapeProvider())
    triage, _rules = enrichment.triage_event(Database(), _event(), "语境", [{"llm_triage": True}])
    assert triage["state"] == "fallback" and triage["reason"] == "malformed_triage_output"


def test_triage_relevant_and_noise(monkeypatch):
    _patch_provider(monkeypatch, _GoodProvider())
    triage, _rules = enrichment.triage_event(Database(), _event(), "语境", [{"llm_triage": True}])
    assert triage["state"] == "done" and triage["is_relevant"] is True
    assert triage["headline"] == "AI 大会召开" and len(triage["brief_points"]) == 2
    _patch_provider(monkeypatch, _NoiseProvider())
    triage, _rules = enrichment.triage_event(Database(), _event(), "语境", [{"llm_triage": True}])
    assert triage["is_relevant"] is False


def test_triage_disabled_rule_skips_llm(monkeypatch):
    def explode(database=None):
        raise AssertionError("LLM must not be constructed when triage is disabled")

    from iptv_pilot.llm import providers

    monkeypatch.setattr(providers, "create_provider", explode)
    triage, _rules = enrichment.triage_event(Database(), _event(), "语境", [{"llm_triage": False}])
    assert triage["state"] == "disabled" and triage["is_relevant"] is True


def test_should_auto_catchup_matrix():
    assert enrichment.should_auto_catchup([{"auto_catchup": "always"}], False) is True
    assert enrichment.should_auto_catchup([{"auto_catchup": "relevant_only"}], True) is True
    assert enrichment.should_auto_catchup([{"auto_catchup": "relevant_only"}], False) is False
    assert enrichment.should_auto_catchup([{"auto_catchup": "off"}, {"auto_catchup": "off"}], True) is False
    assert enrichment.should_auto_catchup([{}], True) is False  # old docs default off


# --- enrichment.run_once pipeline ----------------------------------------------

def test_run_once_enriches_and_writes_fields(monkeypatch):
    monkeypatch.setenv("WATCH_ENABLED", "1")
    _patch_provider(monkeypatch, _GoodProvider())
    rid = ObjectId()
    event_id = ObjectId()
    rule_id = ObjectId()
    db = Database(
        watch_events=[{
            "_id": event_id, "term": "人工智能", "text": "谈到人工智能", "channel_id": "synthetic",
            "epoch": "epoch", "first_at": NOW, "source": "recording", "recording_id": rid,
            "pre_seconds": 30, "post_seconds": 60, "rule_ids": [rule_id],
            "enrichment": {"state": "pending", "ready_at": NOW - timedelta(seconds=1)},
        }],
        watch_rules=[{"_id": rule_id, "llm_triage": True, "filter_noise": True, "auto_catchup": "off"}],
        recordings=[{"_id": rid, "timeline_origin": NOW - timedelta(seconds=30)}],
        live_chunks=[{"_id": "c1", "recording_id": rid, "epoch": "epoch", "lane": "draft",
                      "state": "done", "seq": 0,
                      "segments": [{"start": 25, "end": 35, "text": "发布会现场宣布人工智能"}]}],
    )
    # update_one needs to apply $set on dicts; FakeCollection does that already.
    assert enrichment.run_once(db, NOW) == 1
    event = db.watch_events.rows[0]
    assert event["enrichment"]["state"] == "done"
    assert "发布会现场宣布人工智能" in event["context_text"]
    assert event["triage"]["headline"] == "AI 大会召开"
    assert event["text"] == "谈到人工智能"  # backward compatible


def test_run_once_no_events_or_disabled(monkeypatch):

    monkeypatch.delenv("WATCH_ENABLED", raising=False)
    assert enrichment.run_once(Database(), NOW) == 0


# --- escalation -----------------------------------------------------------------

def _catchup_channel(auth_ok=True):
    return {"channel_id": "synthetic", "name": "合成频道", "m3u_url": "http://example.test/live.m3u",
            "catchup": {"enabled": True, "days": 7, "mode": "append",
                        "health": "ok" if auth_ok else "auth_expired",
                        "source_template": "http://catchup.example.test/vod.m3u8?b={b:utc:%s}&e={e:utc:%s}"}}


def test_event_catchup_window_prefers_epg():
    event = {"first_at": NOW, "term": "人工智能",
             "epg_program": {"title": "新闻联播", "start_time": NOW - timedelta(minutes=20),
                             "end_time": NOW + timedelta(minutes=10)}}
    start, end, title = escalation.event_catchup_window(event)
    assert start == NOW - timedelta(minutes=20) and title == "新闻联播"


def test_event_catchup_window_fallback():
    event = {"first_at": NOW, "term": "人工智能"}
    start, end, title = escalation.event_catchup_window(event)
    assert start == NOW - timedelta(minutes=5) and end == NOW + timedelta(minutes=15)
    assert title == "关注追录 · 人工智能"


def _escalation_db(event_id, *, auth_ok=True, program=True, existing_recording=None):
    event = {"_id": event_id, "channel_id": "synthetic", "first_at": NOW, "term": "人工智能",
             "epg_program": ({"title": "新闻联播", "start_time": NOW - timedelta(minutes=20),
                              "end_time": NOW + timedelta(minutes=5)} if program else None)}
    if existing_recording is not None:
        event["catchup_recording_id"] = existing_recording
    return Database(
        watch_events=[event],
        channels=[_catchup_channel(auth_ok)],
        recordings=([{"_id": existing_recording, "status": "queued"}] if existing_recording else []),
        settings=[{"key": "catchup_config", "value": {"enabled": True, "settle_seconds": 120}}],
    )


def test_escalate_event_schedules_and_writes_back():
    event_id = ObjectId()
    db = _escalation_db(event_id)
    result = escalation.escalate_event(db, db.watch_events.rows[0], now=NOW)
    assert result["recording_id"] and not result["deduplicated"]
    recording = db.recordings.rows[0]
    assert recording["capture_mode"] == "catchup" and recording["program_title"] == "新闻联播"
    assert recording["eligible_at"] == NOW + timedelta(minutes=5) + timedelta(seconds=120)
    event = db.watch_events.rows[0]
    assert event["catchup_state"] == "scheduled"


def test_escalate_event_idempotent_same_program():
    event_id = ObjectId()
    db = _escalation_db(event_id)
    first = escalation.escalate_event(db, db.watch_events.rows[0], now=NOW)
    second_event = {k: v for k, v in db.watch_events.rows[0].items()
                    if k not in {"catchup_recording_id", "catchup_state", "catchup_checked_at"}}
    second_event = dict(second_event, _id=ObjectId())
    db.watch_events.rows.append(second_event)
    second = escalation.escalate_event(db, second_event, now=NOW)
    assert second["deduplicated"] is True and second["recording_id"] == first["recording_id"]
    assert len(db.recordings.rows) == 1  # one archive pull for repeated hits


def test_escalate_event_replay_when_already_recorded():
    rid = ObjectId()
    event_id = ObjectId()
    db = _escalation_db(event_id, existing_recording=rid)
    result = escalation.escalate_event(db, db.watch_events.rows[0], now=NOW)
    assert result["deduplicated"] is True and result["recording_id"] == str(rid)
    assert len(db.recordings.rows) == 1


def test_escalate_event_auth_expired_unavailable():
    event_id = ObjectId()
    db = _escalation_db(event_id, auth_ok=False)
    result = escalation.escalate_event(db, db.watch_events.rows[0], now=NOW)
    assert result["unavailable"] is True and result["recording_id"] is None
    assert db.watch_events.rows[0]["catchup_state"] == "unavailable"
    assert "鉴权" in db.watch_events.rows[0]["catchup_reason"]


# --- delivery reserve/send -------------------------------------------------------

class IncCollection(Collection):
    def update_one(self, query, update, upsert=False, session=None):
        row = self.find_one(query)
        if row is None and upsert:
            row = dict(query)
            row.update(update.get("$setOnInsert", {}))
            self.rows.append(row)
        if row is not None:
            for key, value in update.get("$inc", {}).items():
                row[key] = row.get(key, 0) + value
        return type("Result", (), {"matched_count": 1, "modified_count": 1, "upserted_id": None})()


def _reserve_db(event_extra=None):
    rule_id = ObjectId()
    event_id = ObjectId()
    event = {"_id": event_id, "first_at": NOW, "notification_state": "pending", "rule_ids": [rule_id]}
    event.update(event_extra or {})
    db = Database(
        watch_rules=[{"_id": rule_id, "enabled": True, "notify": True, "daily_limit": 3,
                      "quiet": None, "time_rule": {"timezone": "Asia/Shanghai"},
                      "term_ids": [], "cooldown_minutes": 15}],
        watch_events=[event],
    )
    db.watch_delivery_days = IncCollection()
    return db, event_id


def test_reserve_stamps_ready_at_from_enrichment():
    ready = NOW + timedelta(seconds=60)
    db, event_id = _reserve_db({"enrichment": {"state": "pending", "ready_at": ready}})
    delivery.reserve(db, [event_id], NOW, session=None)
    item = db.watch_deliveries.rows[0]
    assert item["ready_at"] == ready
    assert item["expires_at"] == NOW + timedelta(minutes=5)
    assert db.watch_events.rows[0]["notification_state"] == "queued"
    assert db.watch_delivery_days.rows[0]["count"] == 1


def test_reserve_without_enrichment_is_ready_immediately():
    db, event_id = _reserve_db()  # legacy rc.37-era document
    delivery.reserve(db, [event_id], NOW, session=None)
    assert db.watch_deliveries.rows[0]["ready_at"] == NOW  # old events send without delay


def test_format_alert_plain_and_html_and_links():
    event = {"_id": ObjectId(), "term": "人工智能", "channel_id": "CCTV-1", "first_at": NOW,
             "text": "谈到人工智能", "context_text": "[12:00:00] 发布会现场宣布人工智能\n[12:00:30] 预算翻倍",
             "epg_program": {"title": "新闻联播", "start_time": NOW, "end_time": NOW},
             "triage": {"state": "done", "headline": "AI 大会召开", "brief_points": ["发布新模型"],
                        "is_relevant": True}}
    subject, text_body, html_body = delivery.format_alert(event, "https://tv.example.test")
    assert subject == "直播关注快讯 · 人工智能 · 新闻联播"
    assert "所属节目：新闻联播" in text_body and "快讯：AI 大会召开" in text_body
    assert "#/watch?event=" in text_body and "escalate=1" in text_body
    assert "AI 大会召开" in html_body and "发布新模型" in html_body
    assert "cid:" not in html_body  # no shot requested
    no_link_subject, text_plain, html_plain = delivery.format_alert(event, "")
    assert "行动链接" not in text_plain and "href" not in html_plain
    assert "追录当期完整节目" not in text_plain


def test_format_alert_escaping():
    event = {"_id": ObjectId(), "term": "<script>x</script>", "first_at": NOW, "text": "t",
             "context_text": "<img onerror=1>", "triage": {"headline": "<b>h</b>"}}
    _s, text_body, html_body = delivery.format_alert(event, "")
    assert "<script>" not in html_body and "&lt;script&gt;" in html_body
    assert "<b>" not in html_body


# --- api surface -----------------------------------------------------------------

def test_watch_events_q_matches_context_and_program(monkeypatch):
    monkeypatch.setenv("WATCH_ENABLED", "1")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from iptv_pilot.watch.api import router as watch_router

    def _serialize(value):
        if isinstance(value, ObjectId):
            return str(value)
        if isinstance(value, datetime):
            return value.isoformat()
        if isinstance(value, list):
            return [_serialize(item) for item in value]
        if isinstance(value, dict):
            return {key: _serialize(item) for key, item in value.items()}
        return value

    events = [
        {"_id": ObjectId(), "term": "其他", "text": "无", "channel_id": "c",
         "review_state": "confirmed", "first_at": NOW,
         "context_text": "完整语境提到人工智能芯片", "epg_program": {"title": "新闻联播"}},
        {"_id": ObjectId(), "term": "天气", "text": "晴", "channel_id": "c",
         "review_state": "confirmed", "first_at": NOW - timedelta(seconds=1)},
    ]
    db = Database(watch_events=events)
    app = FastAPI()
    app.include_router(watch_router(lambda: db, _serialize, ObjectId))
    client = TestClient(app)
    by_context = client.get("/api/watch/events", params={"q": "芯片"}).json()["items"]
    assert len(by_context) == 1
    by_program = client.get("/api/watch/events", params={"q": "联播"}).json()["items"]
    assert len(by_program) == 1


def test_watch_events_purged_media_reference_still_unavailable():
    # guard: escalation must not resurrect purged recordings as available media
    from iptv_pilot.watch.recordings import media_reference

    assert media_reference({"media_state": "purged", "file_path": "x"}, {"offset": 1})["state"] == "unavailable"


def test_word_context_keeps_repetitions_and_structured_times():
    rows = [{"start": NOW + timedelta(seconds=i / 2),
             "end": NOW + timedelta(seconds=(i + 1) / 2), "text": word}
            for i, word in enumerate(["今天", "我们", "支持", "合作", "。", "合作", "带来", "机会", "。"])]
    paragraphs = enrichment.context_paragraphs(rows)
    assert len(paragraphs) == 2
    assert paragraphs[0]["text"] == "今天我们支持合作。"
    assert paragraphs[1]["text"] == "合作带来机会。"
    assert paragraphs[0]["start"].tzinfo is not None
    assert paragraphs[1]["end"] >= paragraphs[1]["start"]
    assert "+00:00" in enrichment.join_context(rows)
