"""Replica-set end-to-end tests for Iteration 17 A1 (notification race / refund / degradation)
and A2 (3x4 auto_catchup worker policy matrix and idempotent escalation).
"""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from bson import ObjectId
from pymongo import MongoClient

from iptv_pilot.watch import ENRICHMENT_DEADLINE, delivery, enrichment, escalation, recordings
from iptv_pilot.watch.rules import Rule

DEFAULT_URI = "mongodb://127.0.0.1:27017/?replicaSet=rs0"


_BASE_DATE = datetime.now(UTC).date()


def _utc(hour: int = 12, minute: int = 0, second: int = 0, *, day_offset: int = 0) -> datetime:
    base = _BASE_DATE + timedelta(days=day_offset)
    return datetime(base.year, base.month, base.day, hour, minute, second, tzinfo=UTC)


def _local_day(moment: datetime | None = None, tz_name: str = "Asia/Shanghai") -> str:
    target = moment if moment is not None else _utc(12, 0, 0)
    return target.astimezone(ZoneInfo(tz_name)).date().isoformat()


@pytest.fixture
def database(monkeypatch):
    monkeypatch.setenv("WATCH_ENABLED", "1")
    uri = os.getenv("TEST_MONGODB_URI", DEFAULT_URI)
    require_rs = os.getenv("TEST_REQUIRE_REPLICA_SET", "").strip().lower() in {"1", "true", "yes"}
    client = MongoClient(uri, serverSelectionTimeoutMS=2000)
    try:
        hello = client.admin.command("hello")
        if not hello.get("setName"):
            if require_rs:
                pytest.fail(f"MongoDB replica set required by TEST_REQUIRE_REPLICA_SET=1, got {hello}")
            pytest.skip("MongoDB is not running as a replica set")
    except Exception as exc:
        if require_rs:
            pytest.fail(f"MongoDB replica set required by TEST_REQUIRE_REPLICA_SET=1: {exc}")
        pytest.skip(f"MongoDB unavailable: {exc}")
    name = f"iptv_pilot_test_a1_a2_{uuid4().hex[:10]}"
    db = client[name]
    try:
        recordings.setup(db)
        delivery.setup(db)
        enrichment.setup(db)
        db.watch_events.create_index("enrichment.ready_at")
        yield db
    finally:
        client.drop_database(name)
        client.close()


class CapturingMailProvider:
    sent: list[dict] = []

    def __init__(self, config: dict | None = None, web_base_url: str = "") -> None:
        self.config = config
        self.web_base_url = web_base_url

    @classmethod
    def reset(cls) -> None:
        cls.sent = []

    def send_rich(
        self,
        subject: str,
        text_body: str,
        html_body: str | None = None,
        inline_images: list[tuple[str, bytes, str]] | None = None,
    ) -> bool:
        self.sent.append({
            "subject": subject,
            "text": text_body,
            "html": html_body or "",
            "inline_count": len(inline_images or []),
        })
        return True


def _quota_count(
    db,
    rule_id: ObjectId,
    day: str | None = None,
    *,
    moment: datetime | None = None,
    tz_name: str = "Asia/Shanghai",
) -> int:
    resolved_day = day if day is not None else _local_day(moment, tz_name)
    doc = db.watch_delivery_days.find_one({"_id": f"{rule_id}:{resolved_day}"})
    return int((doc or {}).get("count", 0))


def _triage_payload(is_relevant: bool, *, headline: str = "", points: list[str] | None = None, reason: str = ""):
    return {
        "state": "done",
        "is_relevant": is_relevant,
        "headline": headline,
        "brief_points": points or [],
        "reason": reason,
        "category": "",
    }


def _seed_mail_and_channel(
    db,
    *,
    channel_id: str = "ch-demo",
    channel_name: str = "Demo Tech",
    catchup_enabled: bool = True,
    catchup_days: int = 7,
    catchup_health: str = "ok",
    rule_overrides: dict | None = None,
    insert_epg: bool = True,
    insert_segments: bool = True,
    first_at: datetime | None = None,
) -> tuple[ObjectId, ObjectId, datetime, dict]:
    moment = first_at or _utc(12, 0, 0)
    db.settings.update_one(
        {"key": "push_config"},
        {"$set": {
            "key": "push_config",
            "value": {
                "provider": "email",
                "web_base_url": "https://watch.example.invalid",
                "email": {
                    "host": "smtp.example.invalid",
                    "port": 465,
                    "sender": "bot@example.invalid",
                    "recipient": "ops@example.invalid",
                    "use_ssl": True,
                },
            },
        }},
        upsert=True,
    )
    db.channels.update_one(
        {"channel_id": channel_id},
        {"$set": {
            "channel_id": channel_id,
            "name": channel_name,
            "enabled": True,
            "m3u_url": "http://example.invalid/live.m3u8",
            "catchup": {
                "enabled": catchup_enabled,
                "mode": "default",
                "source_template": "http://example.invalid/catchup?start={utc}&end={utcend}",
                "days": catchup_days,
                "health": catchup_health,
            },
        }},
        upsert=True,
    )
    rule_id = ObjectId()
    rule_doc = {
        "_id": rule_id,
        "name": "Demo Watch Rule",
        "channel_id": channel_id,
        "time_rule": {"weekdays": [0, 1, 2, 3, 4, 5, 6], "time": "00:00", "duration_sec": 86400, "timezone": "Asia/Shanghai"},
        "keywords": ["芯片"],
        "enabled": True,
        "notify": True,
        "quiet": None,
        "daily_limit": 5,
        "cooldown_minutes": 15,
        "pre_seconds": 30,
        "post_seconds": 60,
        "screenshots": 0,
        "llm_triage": True,
        "filter_noise": True,
        "auto_catchup": "off",
    }
    if rule_overrides:
        rule_doc.update(rule_overrides)
    db.watch_rules.insert_one(rule_doc)

    if insert_epg:
        db.epg_programs.insert_one({
            "_id": ObjectId(),
            "channel_id": channel_id,
            "title": "科技午间观察",
            "start_time": moment - timedelta(minutes=15),
            "end_time": moment - timedelta(minutes=1),
        })
    if insert_segments:
        db.watch_segments.insert_many([
            {
                "_id": ObjectId(),
                "channel_id": channel_id,
                "start_at": moment - timedelta(seconds=20),
                "end_at": moment - timedelta(seconds=5),
                "asr_status": "done",
                "text": "主持人：今天关注最新芯片工艺路线。",
            },
            {
                "_id": ObjectId(),
                "channel_id": channel_id,
                "start_at": moment - timedelta(seconds=5),
                "end_at": moment + timedelta(seconds=15),
                "asr_status": "done",
                "text": "记者：新一代自主芯片完成流片。",
            },
        ])

    chunk = {
        "_id": f"chunk-{channel_id}",
        "epoch": "epoch-1",
        "language": "zh",
        "recording_id": None,
        "started_at": moment - timedelta(seconds=10),
    }
    recording = {"_id": None, "channel_id": channel_id, "capture_started_at": moment - timedelta(seconds=10)}
    match = {
        "term": "芯片",
        "term_key": "text:芯片",
        "text": "新一代自主芯片完成流片",
        "offset": 10.0,
        "end_offset": 14.0,
        "verification_forms": ["芯片"],
    }
    with db.client.start_session() as session:
        with session.start_transaction():
            event_id = recordings.store_hit(db, recording, chunk, rule_doc, match, moment, session)
            delivery.reserve(db, [event_id], moment, session)
    return rule_id, event_id, moment, rule_doc


# ---------------------------------------------------------------------------
# A1 Tests
# ---------------------------------------------------------------------------


def test_a1_delivery_waits_for_enrichment_and_sends_brief_when_ready(database):
    CapturingMailProvider.reset()
    rule_id, event_id, first_at, rule_doc = _seed_mail_and_channel(database)

    # At +61s, ready_at (+60s) passed, enrichment still processing -> must wait cleanly
    database.watch_events.update_one(
        {"_id": event_id},
        {"$set": {"enrichment.state": "processing", "enrichment.lease_until": first_at + timedelta(seconds=62)}},
    )
    delivery.send_once(database, first_at + timedelta(seconds=61), provider=CapturingMailProvider)
    assert len(CapturingMailProvider.sent) == 0
    item = database.watch_deliveries.find_one({"_id": event_id, "rule_id": rule_id})
    assert item["state"] == "queued"
    assert _quota_count(database, rule_id) == 1

    # Enrichment completes as relevant at +62s (before deadline_at = +90s)
    with patch(
        "iptv_pilot.watch.enrichment.triage_event",
        return_value=(_triage_payload(True, headline="自主芯片完成流片", points=["最新工艺节点验证"], reason="行业深度报道"), [rule_doc]),
    ):
        enrichment.run_once(database, now=first_at + timedelta(seconds=62))

    delivery.send_once(database, first_at + timedelta(seconds=63), provider=CapturingMailProvider)
    assert len(CapturingMailProvider.sent) == 1
    mail = CapturingMailProvider.sent[0]
    assert "自主芯片完成流片" in mail["subject"] or "自主芯片完成流片" in mail["text"]
    assert "最新工艺节点验证" in mail["text"]
    assert "语境未齐" not in mail["subject"]
    assert "降级发送" not in mail["text"]
    assert f"#/watch?event={event_id}" in mail["text"]
    assert database.watch_events.find_one({"_id": event_id})["notification_state"] == "sent"
    assert database.watch_deliveries.find_one({"_id": event_id})["state"] == "sent"


def test_a1_enrichment_noise_filters_and_refunds_quota_atomically(database):
    CapturingMailProvider.reset()
    rule_id, event_id, first_at, rule_doc = _seed_mail_and_channel(database, rule_overrides={"filter_noise": True})

    # At +61s enrichment runs first and classifies as noise -> immediate atomic refund
    with patch(
        "iptv_pilot.watch.enrichment.triage_event",
        return_value=(_triage_payload(False, reason="广告顺带提及"), [rule_doc]),
    ):
        enrichment.run_once(database, now=first_at + timedelta(seconds=61))

    # Even if delivery runs right up to and past deadline, email must NEVER send and quota stays 0
    delivery.send_once(database, first_at + timedelta(seconds=62), provider=CapturingMailProvider)
    delivery.send_once(database, first_at + timedelta(seconds=120), provider=CapturingMailProvider)
    assert len(CapturingMailProvider.sent) == 0
    item = database.watch_deliveries.find_one({"_id": event_id, "rule_id": rule_id})
    assert item["state"] == "skipped"
    assert item["reason"] == "filtered_noise"
    assert _quota_count(database, rule_id) == 0
    assert database.watch_events.find_one({"_id": event_id})["notification_state"] == "skipped"


def test_a1_filter_noise_false_still_waits_for_enrichment_then_sends_with_brief(database):
    CapturingMailProvider.reset()
    rule_id, event_id, first_at, rule_doc = _seed_mail_and_channel(database, rule_overrides={"filter_noise": False})

    # At +61s while pending, delivery holds in queued (does not fire raw alert early)
    delivery.send_once(database, first_at + timedelta(seconds=61), provider=CapturingMailProvider)
    assert len(CapturingMailProvider.sent) == 0
    assert database.watch_deliveries.find_one({"_id": event_id})["state"] == "queued"

    # Enrichment classifies noise, but filter_noise=False so it must NOT filter/refund; delivery sends brief
    with patch(
        "iptv_pilot.watch.enrichment.triage_event",
        return_value=(_triage_payload(False, headline="周边提及芯片动态", points=["虽非主报道但仍提炼语境"], reason="周边介绍"), [rule_doc]),
    ):
        enrichment.run_once(database, now=first_at + timedelta(seconds=62))

    assert _quota_count(database, rule_id) == 1
    assert database.watch_deliveries.find_one({"_id": event_id})["state"] == "queued"
    delivery.send_once(database, first_at + timedelta(seconds=63), provider=CapturingMailProvider)
    assert len(CapturingMailProvider.sent) == 1
    assert "虽非主报道但仍提炼语境" in CapturingMailProvider.sent[0]["text"]
    assert "降级发送" not in CapturingMailProvider.sent[0]["text"]


def test_a1_worker_crash_recovers_expired_lease_without_extending_deadline(database):
    CapturingMailProvider.reset()
    rule_id, event_id, first_at, rule_doc = _seed_mail_and_channel(database)
    orig_deadline = database.watch_events.find_one({"_id": event_id})["enrichment"]["deadline_at"]
    assert orig_deadline.replace(tzinfo=UTC) == first_at + ENRICHMENT_DEADLINE

    # Simulate crashed worker holding expired processing lease
    database.watch_events.update_one(
        {"_id": event_id},
        {"$set": {
            "enrichment.state": "processing",
            "enrichment.lease_until": first_at + timedelta(seconds=70),
        }},
    )
    with patch(
        "iptv_pilot.watch.enrichment.triage_event",
        return_value=(_triage_payload(True, headline="核心讨论", points=["重启恢复后提炼完成"], reason="恢复"), [rule_doc]),
    ):
        enrichment.run_once(database, now=first_at + timedelta(seconds=71))

    ev = database.watch_events.find_one({"_id": event_id})
    assert ev["enrichment"]["state"] == "done"
    assert ev["enrichment"]["deadline_at"].replace(tzinfo=UTC) == orig_deadline.replace(tzinfo=UTC)

    delivery.send_once(database, first_at + timedelta(seconds=72), provider=CapturingMailProvider)
    assert len(CapturingMailProvider.sent) == 1
    assert "重启恢复后提炼完成" in CapturingMailProvider.sent[0]["text"]


def test_a1_timeout_degradation_sends_once_and_late_noise_never_resends_or_double_refunds(database):
    CapturingMailProvider.reset()
    rule_id, event_id, first_at, rule_doc = _seed_mail_and_channel(database)

    # Before deadline_at (+89s) while enrichment never ran -> waits cleanly
    delivery.send_once(database, first_at + timedelta(seconds=89), provider=CapturingMailProvider)
    assert len(CapturingMailProvider.sent) == 0

    # Past deadline_at (+91s) while enrichment never ran (stays pending)
    delivery.send_once(database, first_at + timedelta(seconds=91), provider=CapturingMailProvider)
    delivery.send_once(database, first_at + timedelta(seconds=95), provider=CapturingMailProvider)
    assert len(CapturingMailProvider.sent) == 1
    mail = CapturingMailProvider.sent[0]
    assert "语境未齐" in mail["subject"]
    assert "降级发送" in mail["text"]
    item = database.watch_deliveries.find_one({"_id": event_id, "rule_id": rule_id})
    assert item["state"] == "sent"
    assert item["reason"] == "enrichment_timeout"
    assert database.watch_events.find_one({"_id": event_id})["notification_state"] == "sent"

    # Late enrichment finally runs and finishes as noise -> must NOT refund already-sent mail or flip notification
    with patch(
        "iptv_pilot.watch.enrichment.triage_event",
        return_value=(_triage_payload(False, reason="延迟完成判噪"), [rule_doc]),
    ):
        enrichment.run_once(database, now=first_at + timedelta(seconds=100))

    assert _quota_count(database, rule_id) == 1
    assert database.watch_deliveries.find_one({"_id": event_id})["state"] == "sent"
    assert database.watch_events.find_one({"_id": event_id})["notification_state"] == "sent"
    assert len(CapturingMailProvider.sent) == 1


@pytest.mark.parametrize(
    ("post_seconds", "expected_offset"),
    [
        (90, 120),
        (85, 115),
    ],
)
def test_a1_high_post_seconds_preserves_30s_enrichment_grace_and_noise_refund(database, post_seconds, expected_offset):
    CapturingMailProvider.reset()
    rule_id, event_id, first_at, rule_doc = _seed_mail_and_channel(
        database,
        channel_id=f"ch-post-{post_seconds}",
        rule_overrides={"post_seconds": post_seconds, "filter_noise": True},
    )
    ev = database.watch_events.find_one({"_id": event_id})
    assert ev["enrichment"]["ready_at"].replace(tzinfo=UTC) == first_at + timedelta(seconds=post_seconds)
    assert ev["enrichment"]["deadline_at"].replace(tzinfo=UTC) == first_at + timedelta(seconds=expected_offset)

    # At +90s (ready_at just reached when post_seconds=90), delivery must NOT degrade prematurely.
    delivery.send_once(database, first_at + timedelta(seconds=90), provider=CapturingMailProvider)
    assert len(CapturingMailProvider.sent) == 0
    assert database.watch_deliveries.find_one({"_id": event_id})["state"] == "queued"

    # At +95s enrichment runs within the 30s grace window and classifies as noise -> atomic refund, 0 sent.
    with patch(
        "iptv_pilot.watch.enrichment.triage_event",
        return_value=(_triage_payload(False, reason="高post秒数窗口判噪"), [rule_doc]),
    ):
        processed = enrichment.run_once(database, now=first_at + timedelta(seconds=95))
    assert processed == 1

    delivery.send_once(database, first_at + timedelta(seconds=96), provider=CapturingMailProvider)
    delivery.send_once(database, first_at + timedelta(seconds=expected_offset + 10), provider=CapturingMailProvider)
    assert len(CapturingMailProvider.sent) == 0
    item = database.watch_deliveries.find_one({"_id": event_id, "rule_id": rule_id})
    assert item["state"] == "skipped"
    assert item["reason"] == "filtered_noise"
    assert _quota_count(database, rule_id) == 0


@pytest.mark.parametrize(
    ("post_seconds", "expected_offset"),
    [
        (90, 120),
        (85, 115),
    ],
)
def test_a1_high_post_seconds_degrades_at_ready_plus_30s_including_unset_fallback(database, post_seconds, expected_offset):
    CapturingMailProvider.reset()
    rule_id, event_id, first_at, _ = _seed_mail_and_channel(
        database,
        channel_id=f"ch-deg-{post_seconds}",
        rule_overrides={"post_seconds": post_seconds},
    )

    # Clear persisted deadline_at to also cover the fallback calculation path from ready_at.
    database.watch_events.update_one({"_id": event_id}, {"$unset": {"enrichment.deadline_at": ""}})
    database.watch_deliveries.update_one({"_id": event_id}, {"$unset": {"deadline_at": ""}})

    # Still waiting at +90s and right before deadline.
    delivery.send_once(database, first_at + timedelta(seconds=90), provider=CapturingMailProvider)
    delivery.send_once(database, first_at + timedelta(seconds=expected_offset - 1), provider=CapturingMailProvider)
    assert len(CapturingMailProvider.sent) == 0

    # Degrades at most once once t >= max(first_at + 90s, ready_at + 30s).
    delivery.send_once(database, first_at + timedelta(seconds=expected_offset), provider=CapturingMailProvider)
    delivery.send_once(database, first_at + timedelta(seconds=expected_offset + 5), provider=CapturingMailProvider)
    assert len(CapturingMailProvider.sent) == 1
    assert "语境未齐" in CapturingMailProvider.sent[0]["subject"]
    assert "降级发送" in CapturingMailProvider.sent[0]["text"]
    item = database.watch_deliveries.find_one({"_id": event_id, "rule_id": rule_id})
    assert item["state"] == "sent"
    assert item["reason"] == "enrichment_timeout"
    assert _quota_count(database, rule_id) == 1


def test_a1_concurrent_delivery_and_enrichment_race_never_sends_and_refunds_together(database):
    for iteration in range(6):
        CapturingMailProvider.reset()
        channel_id = f"ch-race-{iteration}"
        rule_id, event_id, first_at, rule_doc = _seed_mail_and_channel(database, channel_id=channel_id)
        at_deadline = first_at + timedelta(seconds=90)

        def run_delivery():
            delivery.send_once(database, at_deadline, provider=CapturingMailProvider)

        def run_enrichment():
            with patch(
                "iptv_pilot.watch.enrichment.triage_event",
                return_value=(_triage_payload(False, reason="并发噪声"), [rule_doc]),
            ):
                enrichment.run_once(database, now=at_deadline)

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(run_enrichment)
            f2 = pool.submit(run_delivery)
            f1.result()
            f2.result()

        # Run a second cleanup pass to confirm idempotency
        delivery.send_once(database, at_deadline + timedelta(seconds=5), provider=CapturingMailProvider)
        item = database.watch_deliveries.find_one({"_id": event_id, "rule_id": rule_id})
        quota_used = _quota_count(database, rule_id)
        sent_count = len(CapturingMailProvider.sent)
        assert sent_count in (0, 1)
        assert quota_used >= 0
        if sent_count == 1:
            assert item["state"] == "sent"
            assert quota_used == 1
        else:
            assert item["state"] == "skipped"
            assert item["reason"] == "filtered_noise"
            assert quota_used == 0


def test_a1_legacy_watch1_queue_and_lifecycle_protections(database):
    CapturingMailProvider.reset()
    first_at = _utc(12, 0, 0)
    rule_id, legacy_id, _, _ = _seed_mail_and_channel(database, channel_id="ch-legacy", first_at=first_at)
    # Remove enrichment field -> simulates Watch 1.0 queued delivery
    database.watch_events.update_one({"_id": legacy_id}, {"$unset": {"enrichment": ""}})
    database.watch_deliveries.update_one({"_id": legacy_id}, {"$unset": {"deadline_at": ""}})

    delivery.send_once(database, first_at + timedelta(seconds=61), provider=CapturingMailProvider)
    assert len(CapturingMailProvider.sent) == 1
    assert "语境未齐" not in CapturingMailProvider.sent[0]["subject"]

    # Expired waiting delivery (past expires_at) cancels cleanly and refunds quota
    exp_rule_id, expired_id, _, _ = _seed_mail_and_channel(database, channel_id="ch-exp", first_at=first_at)
    database.watch_deliveries.update_one(
        {"_id": expired_id},
        {"$set": {"expires_at": first_at + timedelta(seconds=70)}},
    )
    CapturingMailProvider.reset()
    delivery.send_once(database, first_at + timedelta(seconds=75), provider=CapturingMailProvider)
    assert len(CapturingMailProvider.sent) == 0
    exp_item = database.watch_deliveries.find_one({"_id": expired_id})
    assert exp_item["state"] == "skipped"
    assert exp_item["reason"] == "expired"
    assert _quota_count(database, exp_rule_id) == 0

    # Disabled rule cancels cleanly and refunds quota before sending
    dis_rule_id, dis_id, _, _ = _seed_mail_and_channel(database, channel_id="ch-dis", first_at=first_at)
    database.watch_rules.update_one({"_id": dis_rule_id}, {"$set": {"enabled": False}})
    delivery.send_once(database, first_at + timedelta(seconds=95), provider=CapturingMailProvider)
    assert len(CapturingMailProvider.sent) == 0
    dis_item = database.watch_deliveries.find_one({"_id": dis_id})
    assert dis_item["state"] == "skipped"
    assert dis_item["reason"] == "disabled"
    assert _quota_count(database, dis_rule_id) == 0


# ---------------------------------------------------------------------------
# A2 Tests
# ---------------------------------------------------------------------------


def test_a2_rule_default_auto_catchup_is_off():
    rule = Rule(
        name="Default Rule",
        channel_id="ch-1",
        time_rule={"weekdays": [0], "time": "08:00", "duration_sec": 3600},
        keywords=["test"],
    )
    assert rule.auto_catchup == "off"


@pytest.mark.parametrize(
    ("policy", "expected"),
    [
        ("off", {"relevant": 0, "noise": 0, "error": 0, "disabled": 0}),
        ("relevant_only", {"relevant": 1, "noise": 0, "error": 0, "disabled": 0}),
        ("always", {"relevant": 1, "noise": 1, "error": 1, "disabled": 1}),
    ],
)
def test_a2_full_worker_3x4_auto_catchup_matrix(database, policy, expected):
    first_at = _utc(12, 0, 0)
    for idx, outcome in enumerate(("relevant", "noise", "error", "disabled")):
        channel_id = f"ch-{policy}-{outcome}"
        rule_overrides = {"auto_catchup": policy}
        if outcome == "disabled":
            rule_overrides["llm_triage"] = False
        rule_id, event_id, _, rule_doc = _seed_mail_and_channel(
            database,
            channel_id=channel_id,
            rule_overrides=rule_overrides,
            first_at=first_at + timedelta(minutes=idx),
        )
        run_now = first_at + timedelta(minutes=idx, seconds=65)
        if outcome == "relevant":
            with patch(
                "iptv_pilot.watch.enrichment.triage_event",
                return_value=(_triage_payload(True, headline="要闻", points=["焦点议题"], reason="相关"), [rule_doc]),
            ):
                enrichment.run_once(database, now=run_now)
        elif outcome == "noise":
            with patch(
                "iptv_pilot.watch.enrichment.triage_event",
                return_value=(_triage_payload(False, reason="广告顺带"), [rule_doc]),
            ):
                enrichment.run_once(database, now=run_now)
        elif outcome == "error":
            with patch(
                "iptv_pilot.llm.providers.create_provider",
                side_effect=RuntimeError("mock llm outage"),
            ):
                enrichment.run_once(database, now=run_now)
        else:
            enrichment.run_once(database, now=run_now)

        count = database.recordings.count_documents({"channel_id": channel_id, "capture_mode": "catchup"})
        assert count == expected[outcome], f"policy={policy}, outcome={outcome}: count={count}"
        ev = database.watch_events.find_one({"_id": event_id})
        if expected[outcome] == 1:
            assert ev["catchup_state"] == "scheduled"
            assert ev.get("catchup_recording_id") is not None
        else:
            assert ev.get("catchup_state") in (None, "skipped")


def test_a2_multi_rule_same_event_creates_single_catchup_recording(database):
    first_at = _utc(12, 0, 0)
    rule1_id, event_id, _, rule1_doc = _seed_mail_and_channel(
        database,
        channel_id="ch-multi",
        rule_overrides={"auto_catchup": "always"},
        first_at=first_at,
    )
    rule2_id = ObjectId()
    rule2_doc = {
        "_id": rule2_id,
        "name": "Second Rule",
        "channel_id": "ch-multi",
        "time_rule": {"weekdays": [0, 1, 2, 3, 4, 5, 6], "time": "00:00", "duration_sec": 86400, "timezone": "Asia/Shanghai"},
        "keywords": ["半导体"],
        "enabled": True,
        "notify": True,
        "llm_triage": True,
        "filter_noise": True,
        "auto_catchup": "relevant_only",
    }
    database.watch_rules.insert_one(rule2_doc)
    database.watch_events.update_one({"_id": event_id}, {"$addToSet": {"rule_ids": rule2_id}})

    with patch(
        "iptv_pilot.watch.enrichment.triage_event",
        return_value=(_triage_payload(True, headline="要闻", points=["焦点议题"], reason="相关"), [rule1_doc, rule2_doc]),
    ):
        enrichment.run_once(database, now=first_at + timedelta(seconds=65))

    assert database.recordings.count_documents({"channel_id": "ch-multi", "capture_mode": "catchup"}) == 1


def test_a2_catchup_expired_auth_expired_and_failed_retry(database):
    first_at = _utc(12, 0, 0)

    # 1. Expired catchup (> days=3, using EPG window 5 days old)
    rule1_id, exp_event_id, _, rule1_doc = _seed_mail_and_channel(
        database,
        channel_id="ch-exp-days",
        catchup_days=3,
        rule_overrides={"auto_catchup": "always"},
        insert_epg=False,
        first_at=first_at,
    )
    old_start = first_at - timedelta(days=5)
    database.epg_programs.insert_one({
        "_id": ObjectId(),
        "channel_id": "ch-exp-days",
        "title": "五天前旧节目",
        "start_time": old_start,
        "end_time": old_start + timedelta(minutes=20),
    })
    database.watch_events.update_one(
        {"_id": exp_event_id},
        {"$set": {
            "epg_program": {
                "title": "五天前旧节目",
                "start_time": old_start,
                "end_time": old_start + timedelta(minutes=20),
            }
        }},
    )
    with patch(
        "iptv_pilot.watch.enrichment.triage_event",
        return_value=(_triage_payload(True, headline="旧", reason="旧节目"), [rule1_doc]),
    ):
        enrichment.run_once(database, now=first_at + timedelta(seconds=65))
    exp_ev = database.watch_events.find_one({"_id": exp_event_id})
    assert exp_ev["catchup_state"] == "unavailable"
    assert database.recordings.count_documents({"channel_id": "ch-exp-days"}) == 0

    # 2. auth_expired channel
    rule2_id, auth_event_id, _, rule2_doc = _seed_mail_and_channel(
        database,
        channel_id="ch-auth-exp",
        catchup_health="auth_expired",
        rule_overrides={"auto_catchup": "always"},
        first_at=first_at,
    )
    with patch(
        "iptv_pilot.watch.enrichment.triage_event",
        return_value=(_triage_payload(True, headline="无", reason="鉴权失效"), [rule2_doc]),
    ):
        enrichment.run_once(database, now=first_at + timedelta(seconds=65))
    auth_ev = database.watch_events.find_one({"_id": auth_event_id})
    assert auth_ev["catchup_state"] == "unavailable"
    assert database.recordings.count_documents({"channel_id": "ch-auth-exp"}) == 0

    # 3. Retry failed catchup task cleanly
    rule3_id, retry_event_id, _, rule3_doc = _seed_mail_and_channel(
        database,
        channel_id="ch-retry",
        rule_overrides={"auto_catchup": "always"},
        first_at=first_at,
    )
    with patch(
        "iptv_pilot.watch.enrichment.triage_event",
        return_value=(_triage_payload(True, headline="要闻", points=["焦点议题"], reason="相关"), [rule3_doc]),
    ):
        enrichment.run_once(database, now=first_at + timedelta(seconds=65))
    rec = database.recordings.find_one({"channel_id": "ch-retry", "capture_mode": "catchup"})
    assert rec is not None
    database.recordings.update_one({"_id": rec["_id"]}, {"$set": {"status": "failed", "error": "transient"}})
    retry_ev = database.watch_events.find_one({"_id": retry_event_id})
    result = escalation.escalate_event(database, retry_ev, now=first_at + timedelta(seconds=120))
    assert result["retried"] is True
    assert result["deduplicated"] is False
    assert result["status"] == "queued"
    assert database.recordings.find_one({"_id": rec["_id"]})["status"] == "queued"
