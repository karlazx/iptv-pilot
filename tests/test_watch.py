import os
import smtplib
import socketserver
import ssl
import subprocess
import threading
import time
from datetime import UTC, datetime, timedelta
from email import policy
from email.parser import BytesParser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest
from bson import ObjectId
from fastapi import FastAPI, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.testclient import TestClient
from pymongo import MongoClient

from iptv_pilot.asr import main as asr_main
from iptv_pilot.common.media_refs import MediaReader
from iptv_pilot.recorder import main as recorder
from iptv_pilot.watch import asr, capture, delivery, evidence, prepare_lock, recordings
from iptv_pilot.watch import enrichment as enrichment_mod
from iptv_pilot.watch.api import router
from iptv_pilot.watch.matching import hits, recorded_matches
from iptv_pilot.watch.rules import Rule, active_at, conflict, within_quiet_hours
from iptv_pilot.watch.settings import GIB, Storage, load, save


def rule(**changes):
    return Rule(name="合成规则", channel_id="synthetic", enabled=True, keywords=["人工智能"],
                time_rule={"weekdays": list(range(7)), "time": "00:00", "duration_sec": 86400,
                           "timezone": "Asia/Shanghai"}, **changes).model_dump()


def segment(start, end, text):
    return {"start": start, "end": end, "text": text}


def test_cross_midnight_quiet_and_dst_transition():
    source = rule(quiet={"start": "23:00", "end": "06:00"})
    source["time_rule"].update(weekdays=[0], time="23:30", duration_sec=3600)
    inside = datetime(2026, 11, 16, 16, tzinfo=UTC)
    assert active_at(source, inside)
    assert within_quiet_hours(source, inside)
    assert not active_at(source, inside + timedelta(minutes=30))
    other = rule()
    other["channel_id"] = "other"
    other["time_rule"].update(weekdays=[1], time="00:00", duration_sec=1800)
    assert conflict(source, [other], inside) == other
    other["time_rule"].update(time="00:30")
    assert conflict(source, [other], inside) is None

    source["time_rule"].update(timezone="America/New_York", weekdays=[6], time="02:30")
    assert not active_at(source, datetime(2026, 3, 8, 7, 35, tzinfo=UTC))
    source["time_rule"].update(time="01:30", duration_sec=1200)
    assert active_at(source, datetime(2026, 11, 1, 5, 35, tzinfo=UTC))
    assert not active_at(source, datetime(2026, 11, 1, 6, 35, tzinfo=UTC))


def test_han_alias_across_adjacent_windows_and_scope():
    term_id = str(ObjectId())
    source = rule(term_ids=[term_id], exclude=["天气"])
    terms = {term_id: {"name": "国际机场", "aliases": ["城市机场"], "channel_id": "synthetic"}}
    earlier = [segment(27, 30, "播报人工")]
    current = [segment(30, 32, "智能发展"), segment(33, 36, "城市机场 开航")]
    found = list(hits(source, terms, earlier, current))
    assert [(hit["term"], hit["offset"], hit["end_offset"]) for hit in found] == [
        ("人工智能", 27, 32), ("国际机场", 33, 36),
    ]
    assert not list(hits(source, terms, [], [segment(0, 3, "人工智能和天气预报")]))
    terms[term_id]["channel_id"] = "other"
    assert not list(hits(source, terms, [], [segment(0, 3, "城市机场")]))
    assert list(hits(source, terms, earlier, [segment(90, 93, "智能发展")])) == []
    source["keywords"] = ["AI"]
    assert not list(hits(source, terms, [], [segment(0, 3, "said")]))
    assert list(hits(source, terms, [], [segment(0, 3, "ＡＩ与机器人")]))


def test_simplified_and_traditional_share_a_hit_and_keep_original_evidence():
    source = rule()
    source["keywords"] = ["美国", "美國"]
    previous = [segment(0, 2, "美")]
    current = [segment(2, 3, "國")]
    [hit] = hits(source, {}, previous, current)
    assert (hit["term_key"], hit["offset"], hit["end_offset"]) == ("text:美国", 0, 3)
    assert "國" in hit["text"]
    assert recorded_matches(hit, [segment(0, 3, "美國")])
    assert recorded_matches({**hit, "verification_forms": ["美國"]}, [segment(0, 3, "美国")])
    source["exclude"] = ["农业"]
    assert not list(hits(source, {}, [], [segment(0, 3, "美國農業")]))


def test_media_reference_respects_sealed_epoch_and_gaps():
    capture = datetime(2026, 11, 16, 14, tzinfo=UTC)
    event = {"first_at": capture + timedelta(seconds=6), "epoch": "old", "offset": 4}
    row = {"timeline_origin": capture, "claim_id": "new", "status": "completed",
           "recording_parts": [{"epoch": "old", "sealed": True, "id": "part",
                                "offset": 2, "duration": 5}]}
    assert recordings.media_reference(row, event) == {"state": "available", "part_id": "part", "offset": 4}
    row["recording_parts"][0]["duration"] = 3
    assert recordings.media_reference(row, event) == {"state": "unavailable"}
    row = {"claim_id": "old", "status": "recording"}
    assert recordings.media_reference(row, event) == {"state": "saving"}


def test_api_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("WATCH_ENABLED", raising=False)
    app = FastAPI()

    def database():
        pytest.fail("disabled API must not access MongoDB")

    app.include_router(router(database, lambda item: item, ObjectId))
    client = TestClient(app)
    assert client.get("/api/watch/status").json() == {"enabled": False}
    assert client.get("/api/watch/events").status_code == 404


@pytest.fixture
def database():
    require_rs = os.getenv("TEST_REQUIRE_REPLICA_SET") == "1"
    uri = os.getenv("TEST_MONGODB_URI")
    if not uri:
        if require_rs:
            pytest.fail("TEST_REQUIRE_REPLICA_SET=1 requires TEST_MONGODB_URI")
        pytest.skip("requires isolated MongoDB replica set in TEST_MONGODB_URI")
    with MongoClient(uri, tz_aware=True, serverSelectionTimeoutMS=5000) as client:
        if not client.admin.command("hello").get("setName"):
            if require_rs:
                pytest.fail("TEST_REQUIRE_REPLICA_SET=1 requires MongoDB replica set")
            pytest.skip("requires replica set transactions")
        database = client[f"watch_test_{ObjectId()}"]
        try:
            recordings.setup(database)
            delivery.setup(database)
            enrichment_mod.setup(database)
            yield database
        finally:
            client.drop_database(database)


def test_recording_match_retries_and_delivery_share_one_daily_charge(database, monkeypatch):
    monkeypatch.setenv("WATCH_ENABLED", "1")
    now = datetime.now(UTC)
    row = {"_id": ObjectId(), "channel_id": "synthetic", "claim_id": "epoch",
           "live_epoch": "epoch", "capture_started_at": now - timedelta(seconds=40),
           "status": "recording"}
    database.recordings.insert_one(row)
    allow = {"notify": True, "daily_limit": 1, "cooldown_minutes": 1}
    for keyword in ("美国", "美國"):
        database.watch_rules.insert_one({**rule(**allow), "keywords": [keyword],
                                         "match_since": now - timedelta(minutes=2)})
    chunk = {"_id": "first", "recording_id": row["_id"], "epoch": "epoch", "lane": "draft",
             "state": "done", "done_at": now, "seq": 0, "segments": [segment(10, 11, "谈到美國")]}
    database.live_chunks.insert_one(chunk)
    recordings.run_once(database, delivery.reserve)
    recordings.consume(database, chunk, now, delivery.reserve)
    second = {**chunk, "_id": "second", "seq": 1, "segments": [segment(12, 13, "美国")]}
    recordings.consume(database, second, now, delivery.reserve)
    assert database.watch_events.count_documents({}) == 1
    event = database.watch_events.find_one()
    assert len(event["rule_ids"]) == 2
    # rc.38 Watch 2.0: EPG binding (no rows here -> None) and the enrichment delay gate.
    assert event["epg_program"] is None
    assert event["enrichment"]["state"] == "pending"
    assert now <= event["enrichment"]["ready_at"] <= event["first_at"] + timedelta(seconds=90)
    assert event["enrichment"]["deadline_at"] == event["first_at"] + timedelta(seconds=90)
    assert database.watch_event_points.count_documents({"event_id": event["_id"]}) == 2
    assert database.watch_deliveries.count_documents({}) == 1
    assert database.watch_deliveries.find_one()["ready_at"] == event["enrichment"]["ready_at"]
    assert database.watch_delivery_days.find_one()["count"] == 1
    assert not list(recordings.recent_chunks(database, now))

    database.settings.insert_one({"key": "push_config", "value": {"email": {
        "host": "smtp.example.test", "sender": "from@example.test", "recipient": "to@example.test",
    }}})
    sent = []

    class Provider:
        def __init__(self, config, web_base_url=""):
            assert config["recipient"] == "to@example.test"

        def send_rich(self, subject, text_body, html_body=None, inline_images=None):
            sent.append((subject, text_body, html_body))
            return True

    # Deliveries wait for the enrichment ready_at (45–90s after the hit).
    later = now + timedelta(seconds=120)
    delivery.send_once(database, later, Provider)
    delivery.send_once(database, later, Provider)
    assert len(sent) == 1
    subject, text_body, html_body = sent[0]
    assert subject.startswith("直播关注快讯 · ") and text_body != html_body

    transcript = database.transcripts.insert_one({"segments": [segment(10, 11, "美國")]}).inserted_id
    database.recordings.update_one({"_id": row["_id"]}, {"$set": {
        "status": "asr_done", "asr_state": "done", "file_path": "synthetic.ts", "transcript_id": transcript,
    }})
    recordings.review_events(database, now + timedelta(minutes=1))
    event = database.watch_events.find_one()
    assert event["review_state"] == "confirmed"
    assert event["notification_state"] == "sent"
    assert database.watch_deliveries.count_documents({}) == 1


def test_conflicting_enabled_rules_are_blocked_by_api(database, monkeypatch):
    monkeypatch.setenv("WATCH_ENABLED", "1")
    database.channels.insert_many([
        {"channel_id": "synthetic"},
        {"channel_id": "other"},
        {"channel_id": "third"},
        {"channel_id": "fourth"},
    ])
    app = FastAPI()

    def parse_id(value):
        if not ObjectId.is_valid(value):
            raise HTTPException(404)
        return ObjectId(value)

    def serialize(value):
        from fastapi.encoders import jsonable_encoder

        return jsonable_encoder(value, custom_encoder={ObjectId: str})

    app.include_router(router(lambda: database, serialize, parse_id))
    client = TestClient(app)

    # 1. Default max_concurrent_channels == 2 allows two channels, blocks third.
    assert load(database).max_concurrent_channels == 2
    first = client.post("/api/watch/rules", json=rule())
    assert first.status_code == 201
    second = client.post("/api/watch/rules", json={**rule(), "channel_id": "other"})
    assert second.status_code == 201
    third_payload = {**rule(), "channel_id": "third"}
    assert client.post("/api/watch/rules", json=third_payload).status_code == 409
    # Disabling one frees a concurrency slot; same-channel different-language always conflicts.
    first_id = first.json()["_id"]
    second_id = second.json()["_id"]
    assert client.put(f"/api/watch/rules/{first_id}", json={**rule(), "enabled": False}).status_code == 200
    third = client.post("/api/watch/rules", json=third_payload)
    assert third.status_code == 201
    third_id = third.json()["_id"]
    assert client.post("/api/watch/rules", json={**rule(), "channel_id": "other", "language": "en"}).status_code == 409

    # 2. Raising limit to 3 allows three concurrent channels and blocks the fourth.
    save(database, Storage(max_concurrent_channels=3))
    assert client.put(f"/api/watch/rules/{first_id}", json={**rule(), "enabled": True}).status_code == 200
    assert client.post("/api/watch/rules", json={**rule(), "channel_id": "fourth"}).status_code == 409

    # 3. Tightening limit to 1 preserves strict single-channel enforcement.
    assert client.put(f"/api/watch/rules/{second_id}", json={**rule(), "channel_id": "other", "enabled": False}).status_code == 200
    assert client.put(f"/api/watch/rules/{third_id}", json={**third_payload, "enabled": False}).status_code == 200
    save(database, Storage(max_concurrent_channels=1))
    assert client.post("/api/watch/rules", json={**rule(), "channel_id": "other"}).status_code == 409
    assert client.put(f"/api/watch/rules/{first_id}", json={**rule(), "enabled": False}).status_code == 200
    assert client.post("/api/watch/rules", json={**rule(), "channel_id": "other"}).status_code == 201


@pytest.mark.parametrize(("failure", "state", "remaining"), [
    (smtplib.SMTPDataError(554, b"synthetic rejection"), "failed", 0),
    (smtplib.SMTPServerDisconnected("synthetic disconnect"), "unknown", 1),
])
def test_delivery_failure_preserves_budget_only_when_outcome_unknown(
    database, monkeypatch, failure, state, remaining,
):
    monkeypatch.setenv("WATCH_ENABLED", "1")
    now = datetime.now(UTC)
    rule_id = database.watch_rules.insert_one(rule(notify=True, daily_limit=1)).inserted_id
    event_id = database.watch_events.insert_one({
        "first_at": now, "term": "人工智能", "text": "人工智能", "channel_id": "synthetic",
        "notification_state": "pending", "rule_ids": [rule_id],
    }).inserted_id
    second_id = database.watch_events.insert_one({
        "first_at": now, "notification_state": "pending", "rule_ids": [rule_id],
    }).inserted_id
    with database.client.start_session() as session:
        session.with_transaction(lambda tx: delivery.reserve(database, {event_id, second_id}, now, tx))
    assert database.watch_events.find_one({"_id": second_id})["notification_reason"] == "daily_limit"
    database.settings.insert_one({"key": "push_config", "value": {"email": {
        "host": "smtp.example.test", "sender": "from@example.test", "recipient": "to@example.test",
    }}})
    attempted = []

    class Provider:
        def __init__(self, config, web_base_url=""):
            pass

        def send_rich(self, subject, text_body, html_body=None, inline_images=None):
            attempted.append(subject)
            raise failure

    for _ in range(2):
        delivery.send_once(database, now, Provider)
    assert len(attempted) == 1
    assert database.watch_events.find_one({"_id": event_id})["notification_state"] == state
    assert database.watch_delivery_days.find_one()["count"] == remaining


def test_capture_yields_to_recording_and_reuses_only_live_epoch(database, monkeypatch):
    monkeypatch.setenv("LIVE_ASR_ENABLED", "1")
    now = datetime.now(UTC)
    database.watch_rules.insert_one({**rule(), "match_since": now - timedelta(minutes=1)})
    assert capture.capture_plan(database, now) == capture.Plan("independent", "synthetic", "auto")

    booking = database.recordings.insert_one({
        "channel_id": "another-channel", "status": "queued",
        "scheduled_start": now + timedelta(seconds=8), "end_time": now + timedelta(minutes=5),
    }).inserted_id
    assert capture.capture_plan(database, now).state == "paused_recording_priority"
    database.recordings.update_one({"_id": booking}, {"$set": {
        "channel_id": "synthetic", "status": "recording", "claim_id": "current",
        "live_epoch": "older", "live_state": "streaming",
    }})
    assert capture.capture_plan(database, now).state == "recording_without_live_asr"
    database.recordings.update_one({"_id": booking}, {"$set": {"live_epoch": "current"}})
    assert capture.capture_plan(database, now).state == "reuse_recording"


def test_record_time_asr_has_priority_over_watch(database, monkeypatch):
    from iptv_pilot.asr import live

    monkeypatch.setenv("LIVE_ASR_ENABLED", "1")
    monkeypatch.setenv("WATCH_ENABLED", "1")
    processed = []
    stream_job = iter([True, False])
    monkeypatch.setattr(live, "run_once", lambda db: next(stream_job, False))
    monkeypatch.setattr(asr_main, "claim_job", lambda db: {"id": "scheduled"})
    monkeypatch.setattr(asr_main, "process_recording", lambda db, job: processed.append(job["id"]))
    monkeypatch.setattr(asr, "run_once", lambda db: processed.append("watch"))
    asr_main.run_once(database)
    assert processed == ["scheduled"]
    monkeypatch.setattr(asr_main, "claim_job", lambda db: None)
    asr_main.run_once(database)
    assert processed == ["scheduled", "watch"]


def test_single_capture_slot_fences_expired_owner(database, tmp_path):
    prepare_lock(database, "capture")
    first = capture.Collector(database, "unused", tmp_path)
    second = capture.Collector(database, "unused", tmp_path)
    now = datetime.now(UTC)
    assert first.renew(now)
    assert not second.renew(now)
    later = now + capture.LEASE + timedelta(seconds=1)
    assert not first.renew(later)
    assert second.renew(later)
    first.status_many([capture.Plan("stale", "synthetic")], later)
    assert database.watch_runtime.find_one({"_id": "capture"}).get("state") != "stale"


def test_independent_http_capture_transcription_evidence_and_expiry(database, tmp_path, monkeypatch):
    ffmpeg = pytest.importorskip("imageio_ffmpeg").get_ffmpeg_exe()
    monkeypatch.setenv("WATCH_ENABLED", "1")
    monkeypatch.setenv("WATCH_MEDIA_ROOT", str(tmp_path / "watch-media"))
    monkeypatch.setenv("ASR_BACKEND", "mock")
    monkeypatch.setattr(capture, "SEGMENT_SECONDS", 1)
    monkeypatch.setattr(capture, "RECORDING_RESERVE", 0)
    monkeypatch.setattr(evidence, "RECORDING_RESERVE", 0)
    feed = tmp_path / "feed"
    feed.mkdir()
    media = tmp_path / "watch-media"
    media.mkdir()
    subprocess.run([
        ffmpeg, "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=10",
        "-f", "lavfi", "-i", "sine=frequency=440", "-t", "4", "-c:v", "mpeg2video",
        "-g", "10", "-c:a", "aac", "-f", "mpegts", str(feed / "sample.ts"),
    ], check=True, timeout=15)

    class QuietHandler(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=feed))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    collector = capture.Collector(database, ffmpeg, media)
    try:
        prepare_lock(database, "capture")
        database.channels.insert_one({"channel_id": "synthetic", "enabled": True})
        database.sources.insert_one({
            "channel_id": "synthetic", "source_id": "loopback", "enabled": True,
            "url": f"http://127.0.0.1:{server.server_port}/sample.ts",
        })
        now = datetime.now(UTC)
        database.watch_rules.insert_one({**rule(post_seconds=2, pre_seconds=0),
                                         "keywords": ["watch transcript"], "match_since": now - timedelta(minutes=1)})
        collector.tick(now)
        assert "synthetic" in collector.streams
        assert collector.streams["synthetic"].child.wait(timeout=10) == 0
        collector.tick(datetime.now(UTC))
        rows = list(database.watch_segments.find().sort("seq", 1))
        assert len(rows) >= 3
        assert len({row["epoch"] for row in rows}) == 1
        assert all(row["end_at"] > row["start_at"] for row in rows)
        assert all((media / row["relative_path"]).stat().st_size == row["size_bytes"] for row in rows)
        assert not database.recordings.count_documents({})

        for _ in rows:
            assert asr.run_once(database, root=media)
        recordings.run_once(database, delivery.reserve)
        assert database.watch_events.count_documents({}) == 1
        event = database.watch_events.find_one()
        assert event["source"] == "independent" and event["recording_id"] is None
        evidence.setup(database)
        evidence.run_once(database, ffmpeg, root=media)
        updated = database.watch_events.find_one({"_id": event["_id"]})
        assert updated["evidence"]["state"] == "available", updated["evidence"]
        assert 1 <= len(updated["evidence"]["screenshots"]) <= 2
        assert asr.run_once(database, root=media)
        assert database.watch_events.find_one({"_id": event["_id"]})["review_state"] == "confirmed"

        app = FastAPI()
        app.include_router(router(lambda: database,
                                  lambda value: jsonable_encoder(value, custom_encoder={ObjectId: str}), ObjectId))
        client = TestClient(app)
        detail = client.get(f"/api/watch/events/{event['_id']}").json()
        assert "relative_path" not in str(detail)
        video_url = detail["media"]["url"]
        response = client.get(video_url, headers={"Range": "bytes=0-31"})
        assert response.status_code == 206 and len(response.content) == 32
        assert client.get(video_url.split("?")[0]).status_code == 403
        picture = client.get(detail["evidence"]["screenshots"][0]["url"])
        assert picture.status_code == 200 and picture.content.startswith(b"\xff\xd8")
        expires = updated["evidence"]["expires_at"]
        path = media / updated["evidence"]["clip"]["relative_path"]
        with MediaReader(database, path):
            evidence.reap(database, media, expires)
            assert path.exists()
        evidence.reap(database, media, expires)
        assert not path.exists()
        assert client.get(video_url).status_code == 410
        assert client.get(f"/api/watch/events/{event['_id']}").json()["text"] == event["text"]

        first_path = media / rows[0]["relative_path"]
        later = datetime.now(UTC) + timedelta(minutes=31)
        with MediaReader(database, first_path):
            collector.trim(later, set())
            assert first_path.exists()
        collector.trim(later, set())
        assert not database.watch_segments.count_documents({})
        assert not list(media.rglob("part-*.ts"))
    finally:
        collector.finish()
        server.shutdown()
        thread.join(timeout=3)
        server.server_close()


def test_storage_reconfiguration_and_evidence_budget(database):
    assert load(database) == Storage(cache_minutes=30, cache_gib=8, evidence_gib=100, retention_days=30)
    setting = Storage(cache_minutes=45, cache_gib=12, evidence_gib=1, retention_days=45)
    save(database, setting)
    assert load(database) == setting
    now = datetime.now(UTC)
    database.watch_events.insert_one({"evidence": {"state": "available", "bytes": GIB - 100,
                                                  "expires_at": now + timedelta(days=30)}})
    database.watch_events.insert_one({"source": "independent", "evidence_scope": "synthetic-window",
                                     "created_at": now, "evidence": {"state": "pending", "next_at": now}})
    evidence.setup(database)
    event = evidence.claim(database, now)
    assert evidence.reserve(database, event, setting, 101, disk_free=1000 * GIB) is None
    assert database.watch_events.count_documents({"evidence.state": "available"}) == 1


def test_watch_mail_is_delivered_once_to_a_loopback_smtp_receiver(database, tmp_path, monkeypatch):
    monkeypatch.setenv("WATCH_ENABLED", "1")
    certificate, key = tmp_path / "test.crt", tmp_path / "test.key"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                    "-keyout", str(key), "-out", str(certificate), "-days", "1",
                    "-subj", "/CN=localhost"], check=True, capture_output=True, timeout=10)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(certificate, key)
    received = []

    class Receiver(socketserver.StreamRequestHandler):
        def handle(self):
            self.wfile.write(b"220 local watch test\r\n")
            while line := self.rfile.readline():
                command = line.split(None, 1)[0].upper()
                if command == b"DATA":
                    self.wfile.write(b"354 end with dot\r\n")
                    data = bytearray()
                    while (item := self.rfile.readline()) not in (b".\r\n", b""):
                        data.extend(item)
                    received.append(BytesParser(policy=policy.default).parsebytes(data))
                if command == b"QUIT":
                    self.wfile.write(b"221 goodbye\r\n")
                    return
                self.wfile.write(b"250 accepted\r\n")

    class Server(socketserver.TCPServer):
        def get_request(self):
            listener, address = super().get_request()
            return tls.wrap_socket(listener, server_side=True), address

    with Server(("127.0.0.1", 0), Receiver) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            now = datetime.now(UTC)
            rule_id = database.watch_rules.insert_one(rule(notify=True)).inserted_id
            event_id = database.watch_events.insert_one({
                "first_at": now, "term": "人工智能", "text": "合成节目提到人工智能", "channel_id": "synthetic",
                "notification_state": "pending", "rule_ids": [rule_id],
            }).inserted_id
            database.settings.insert_one({"key": "push_config", "value": {"email": {
                "host": "127.0.0.1", "port": server.server_address[1], "use_ssl": True,
                "sender": "sender@example.test", "recipient": "receiver@example.test",
            }}})
            with database.client.start_session() as session:
                session.with_transaction(lambda tx: delivery.reserve(database, {event_id}, now, tx))
            delivery.send_once(database, now)
            delivery.send_once(database, now)
            assert len(received) == 1
            assert received[0]["To"] == "receiver@example.test"
            plain = received[0].get_body(preferencelist=("plain",)).get_content()
            assert "实时关注快讯" in plain and "人工智能" in plain
            assert received[0].get_body(preferencelist=("html",)) is not None
            assert database.watch_events.find_one({"_id": event_id})["notification_state"] == "sent"
        finally:
            server.shutdown()
            thread.join(timeout=3)


def test_scheduled_recording_starts_after_independent_capture_yields(database, tmp_path, monkeypatch):
    ffmpeg = pytest.importorskip("imageio_ffmpeg").get_ffmpeg_exe()
    for name, value in (("LIVE_ASR_ENABLED", "0"), ("RECORDING_MIN_BYTES", "1"),
                        ("RECORDING_MIN_WINDOW_SECONDS", "1"), ("RECORDING_ENCODE_ENABLED", "false"),
                        ("RECORDING_MIN_DURATION_RATIO", "0.5")):
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(recorder, "RECORDING_ROOT", tmp_path / "recordings")
    monkeypatch.setattr(capture, "RECORDING_RESERVE", 0)
    stream, media = tmp_path / "stream.ts", tmp_path / "watch"
    media.mkdir()
    subprocess.run([
        ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=12",
        "-f", "lavfi", "-i", "sine=frequency=440", "-t", "8", "-c:v", "mpeg2video",
        "-c:a", "aac", "-f", "mpegts", str(stream),
    ], check=True, timeout=12)
    requests = []
    connected = threading.Event()

    class Feed(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def copyfile(self, source, output):
            requests.append(time.monotonic())
            connected.set()
            try:
                while data := source.read(3000):
                    output.write(data)
                    output.flush()
                    time.sleep(0.02)
            except (BrokenPipeError, ConnectionResetError):
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Feed, directory=tmp_path))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    collector = capture.Collector(database, ffmpeg, media)
    try:
        prepare_lock(database, "capture")
        database.channels.insert_one({"channel_id": "synthetic", "enabled": True})
        database.sources.insert_one({"channel_id": "synthetic", "source_id": "loop", "enabled": True,
            "url": f"http://127.0.0.1:{server.server_port}/stream.ts"})
        before = datetime.now(UTC)
        database.watch_rules.insert_one({**rule(), "match_since": before - timedelta(minutes=1)})
        collector.tick(before)
        assert connected.wait(5)
        independent = collector.streams["synthetic"]
        assert independent.child.poll() is None
        starts = datetime.now(UTC)
        end = starts + timedelta(seconds=7)
        booking = database.recordings.insert_one({"channel_id": "synthetic", "status": "queued",
            "scheduled_start": starts, "start_time": starts, "scheduled_end": end, "end_time": end,
            "program_title": "scheduled synthetic feed", "asr_enabled": False}).inserted_id
        collector.tick(starts)
        assert independent.child.poll() is not None and "synthetic" not in collector.streams
        recorder.run_once(database)
        actual = database.recordings.find_one({"_id": booking})
        assert actual["status"] == "completed", actual.get("error")
        assert actual["size_bytes"] > 0 and len(requests) >= 2

        # Even with API-token authentication enabled, the browser can seek a short-lived signed recording URL.
        from iptv_pilot.web import main as web

        monkeypatch.setattr(web, "database", database)
        monkeypatch.setenv("WATCH_ENABLED", "1")
        monkeypatch.setenv("WEB_API_TOKEN", "synthetic-watch-test")
        monkeypatch.setenv("RECORDINGS_ROOT", str(tmp_path / "recordings"))
        monkeypatch.setenv("MEDIA_CACHE_DIR", str(tmp_path / "playback"))
        point = database.watch_events.insert_one({
            "recording_id": booking, "epoch": actual["claim_id"], "offset": 1,
            "first_at": actual["capture_started_at"] + timedelta(seconds=1),
        }).inserted_id
        client = TestClient(web.app)
        detail = f"/api/watch/events/{point}"
        assert client.get(detail).status_code == 401
        url = client.get(detail, headers={"Authorization": "Bearer synthetic-watch-test"}).json()["media"]["url"]
        response = client.get(url, headers={"Range": "bytes=0-31"})
        assert response.status_code == 206, response.text
    finally:
        collector.finish()
        server.shutdown()
        thread.join(timeout=3)
        server.server_close()
