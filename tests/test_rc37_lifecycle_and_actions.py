"""Iteration 13 (rc.37): knowledge-preserving media lifecycle, dual-mode rich
email, and watch search filtering.  All fixtures are synthetic; no real media,
credentials, or personal sources are involved.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from bson import ObjectId
from fastapi import FastAPI
from fastapi.testclient import TestClient

from iptv_pilot.common.media_refs import MediaReader
from iptv_pilot.push import providers
from iptv_pilot.push import settings as push_settings
from iptv_pilot.recorder import lifecycle
from iptv_pilot.settings import catalog
from iptv_pilot.watch.api import router as watch_router
from iptv_pilot.watch.recordings import media_reference
from iptv_pilot.web import main as web_main
from tests.test_rc29_multipart_encode import FakeCollection


class FakeDatabase:
    def __init__(self, **collections):
        self.recordings = FakeCollection(collections.get("recordings"))
        self.settings = FakeCollection(collections.get("settings"))
        self.bookmarks = FakeCollection(collections.get("bookmarks"))
        self.summaries = FakeCollection(collections.get("summaries"))
        self.transcripts = FakeCollection(collections.get("transcripts"))
        self.screen_text_tracks = FakeCollection(collections.get("screen_text_tracks"))
        self.media_readers = FakeCollection()
        self.channels = FakeCollection(collections.get("channels"))


def _old_recording(rid, path, *, status="summarized", age_days=40, **extra):
    now = datetime.now(UTC)
    row = {
        "_id": rid,
        "channel_id": "CCTV-1",
        "program_title": "合成节目",
        "status": status,
        "asr_enabled": True,
        "asr_state": "done",
        "encode_status": "done",
        "ocr_state": "done",
        "start_time": now - timedelta(days=age_days),
        "completed_at": now - timedelta(days=age_days),
        "file_path": str(path),
        "size_bytes": path.stat().st_size if path.is_file() else 0,
    }
    row.update(extra)
    return row


def _enable(db, **overrides):
    payload = {"enabled": True, "retention_days": 30, "interval_seconds": 86400,
               "min_free_gib": 0.0, "batch_limit": 20}
    payload.update(overrides)
    catalog.save_media_lifecycle(db, payload)
    return catalog.load_media_lifecycle(db)


# --- managed settings defaults ------------------------------------------------

def test_media_lifecycle_defaults_are_safe():
    db = FakeDatabase()
    cfg = catalog.load_media_lifecycle(db)
    assert cfg["enabled"] is False
    assert cfg["retention_days"] == 0
    assert cfg["interval_seconds"] == 86400
    assert cfg["min_free_gib"] == 20.0
    assert cfg["batch_limit"] == 20
    assert "media_lifecycle" in catalog.SECTIONS


def test_media_lifecycle_normalizes_and_clamps():
    db = FakeDatabase()
    catalog.save_media_lifecycle(db, {"enabled": True, "interval_seconds": 10,
                                      "retention_days": -5, "batch_limit": 9999})
    cfg = catalog.load_media_lifecycle(db)
    assert cfg["enabled"] is True
    assert cfg["interval_seconds"] == 3600  # clamped to minimum
    assert cfg["retention_days"] == 0
    assert cfg["batch_limit"] == 500


# --- purge behaviour ----------------------------------------------------------

def test_purge_disabled_is_noop(tmp_path, monkeypatch):
    monkeypatch.setenv("RECORDINGS_ROOT", str(tmp_path))
    f = tmp_path / "a.ts"
    f.write_bytes(b"x" * 5000)
    db = FakeDatabase(recordings=[_old_recording("r1", f)])
    stats = lifecycle.purge_once(db)  # default disabled
    assert stats["ran"] is False
    assert f.is_file()
    assert db.recordings.rows[0].get("media_state") is None


def test_purge_retention_deletes_video_keeps_knowledge(tmp_path, monkeypatch):
    monkeypatch.setenv("RECORDINGS_ROOT", str(tmp_path))
    f = tmp_path / "show.ts"
    f.write_bytes(b"v" * 8000)
    rid = ObjectId()
    db = FakeDatabase(
        recordings=[_old_recording(rid, f)],
        transcripts=[{"_id": ObjectId(), "recording_id": rid, "full_text": "原文"}],
        summaries=[{"_id": ObjectId(), "recording_id": rid, "summary_text": "摘要"}],
        screen_text_tracks=[{"_id": rid, "state": "done", "spans": [{"text": "字幕"}]}],
    )
    _enable(db, retention_days=30)
    stats = lifecycle.purge_once(db)
    assert stats["ran"] is True and stats["purged"] == 1
    assert stats["freed_bytes"] == 8000
    assert stats["trigger"] == "retention"
    assert not f.exists()  # video reclaimed
    row = db.recordings.rows[0]
    assert row["media_state"] == "purged"
    assert row["encode_status"] == "purged"
    assert row["purged_bytes"] == 8000
    assert row["program_title"] == "合成节目"  # metadata preserved
    # knowledge rows untouched
    assert len(db.transcripts.rows) == 1
    assert len(db.summaries.rows) == 1
    assert len(db.screen_text_tracks.rows) == 1
    assert db.recordings.find_one({"_id": rid}) is not None  # row NOT deleted


def test_purge_skips_recent_recordings(tmp_path, monkeypatch):
    monkeypatch.setenv("RECORDINGS_ROOT", str(tmp_path))
    f = tmp_path / "recent.ts"
    f.write_bytes(b"v" * 4000)
    db = FakeDatabase(recordings=[_old_recording("r1", f, age_days=5)])
    _enable(db, retention_days=30)
    stats = lifecycle.purge_once(db)
    assert stats["purged"] == 0
    assert f.is_file()


def test_purge_bookmark_exemption_recording_and_summary(tmp_path, monkeypatch):
    monkeypatch.setenv("RECORDINGS_ROOT", str(tmp_path))
    f1, f2, f3 = (tmp_path / n for n in ("a.ts", "b.ts", "c.ts"))
    for f in (f1, f2, f3):
        f.write_bytes(b"v" * 3000)
    rid1, rid2, rid3 = ObjectId(), ObjectId(), ObjectId()
    sid = ObjectId()
    db = FakeDatabase(
        recordings=[_old_recording(rid1, f1), _old_recording(rid2, f2), _old_recording(rid3, f3)],
        bookmarks=[{"item_type": "recording", "item_id": rid1},
                   {"item_type": "summary", "item_id": sid}],
        summaries=[{"_id": sid, "recording_id": rid2}],
    )
    _enable(db, retention_days=30)
    stats = lifecycle.purge_once(db)
    assert stats["purged"] == 1  # only rid3
    assert f1.is_file() and f2.is_file()  # bookmarked (direct + via summary)
    assert not f3.exists()
    assert db.recordings.find_one({"_id": rid3})["media_state"] == "purged"


@pytest.mark.parametrize("extra", [
    {"status": "asr_processing"},
    {"status": "completed", "asr_enabled": True, "asr_state": "processing"},
    {"status": "asr_done", "llm_enabled": True, "summary_state": None},
    {"encode_status": "encoding"},
    {"encode_status": "pending"},
    {"ocr_state": "processing"},
    {"ocr_state": "pending"},
    {"ocr_state": "retryable"},
    {"aux_pending_until": datetime.now(UTC) + timedelta(hours=1)},
    {"analysis_edit_lease": datetime.now(UTC) + timedelta(hours=1)},
])
def test_purge_in_flight_exemption(tmp_path, monkeypatch, extra):
    monkeypatch.setenv("RECORDINGS_ROOT", str(tmp_path))
    f = tmp_path / "busy.ts"
    f.write_bytes(b"v" * 3000)
    db = FakeDatabase(recordings=[_old_recording("r1", f, **extra)])
    _enable(db, retention_days=30)
    stats = lifecycle.purge_once(db)
    assert stats["purged"] == 0
    assert f.is_file()
    assert db.recordings.rows[0].get("media_state") is None


def test_purge_read_lock_exemption(tmp_path, monkeypatch):
    monkeypatch.setenv("RECORDINGS_ROOT", str(tmp_path))
    f = tmp_path / "locked.ts"
    f.write_bytes(b"v" * 3000)
    rid = ObjectId()
    db = FakeDatabase(recordings=[_old_recording(rid, f)])
    _enable(db, retention_days=30)
    with MediaReader(db, str(f)):  # active cross-process reader lease
        stats = lifecycle.purge_once(db)
    assert stats["purged"] == 0
    assert stats["skipped"] >= 1
    assert f.is_file()  # protected by lease
    assert db.recordings.rows[0].get("media_state") is None


def test_purge_low_disk_watermark(tmp_path, monkeypatch):
    monkeypatch.setenv("RECORDINGS_ROOT", str(tmp_path))
    f = tmp_path / "old.ts"
    f.write_bytes(b"v" * 3000)
    db = FakeDatabase(recordings=[_old_recording("r1", f, age_days=1)])
    # retention off, but require absurd free space -> low_disk trigger fires.
    _enable(db, retention_days=0, min_free_gib=100000.0)
    stats = lifecycle.purge_once(db)
    assert stats["ran"] is True
    assert stats["trigger"] == "low_disk"
    assert stats["purged"] == 1
    assert not f.exists()


def test_purge_batch_limit(tmp_path, monkeypatch):
    monkeypatch.setenv("RECORDINGS_ROOT", str(tmp_path))
    rows = []
    for i in range(5):
        f = tmp_path / f"v{i}.ts"
        f.write_bytes(b"v" * 1000)
        rows.append(_old_recording(ObjectId(), f, age_days=40 + i))
    db = FakeDatabase(recordings=rows)
    _enable(db, retention_days=30, batch_limit=2)
    stats = lifecycle.purge_once(db)
    assert stats["purged"] == 2
    assert sum(1 for r in db.recordings.rows if r.get("media_state") == "purged") == 2


def test_purge_multipart_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("RECORDINGS_ROOT", str(tmp_path))
    main = tmp_path / "main.mp4"
    p1 = tmp_path / "p1.ts"
    p2 = tmp_path / "p2.ts"
    main.write_bytes(b"m" * 2000)
    p1.write_bytes(b"a" * 1000)
    p2.write_bytes(b"b" * 1000)
    rid = ObjectId()
    row = _old_recording(rid, main)
    row["recording_parts"] = [{"id": "p1", "path": str(p1)}, {"id": "p2", "path": str(p2)}]
    db = FakeDatabase(recordings=[row])
    _enable(db, retention_days=30)
    stats = lifecycle.purge_once(db)
    assert stats["purged"] == 1
    assert stats["freed_bytes"] == 4000
    assert not main.exists() and not p1.exists() and not p2.exists()


def test_unknown_free_space_does_not_trigger_low_disk(tmp_path, monkeypatch):
    monkeypatch.setenv("RECORDINGS_ROOT", str(tmp_path))
    f = tmp_path / "a.ts"
    f.write_bytes(b"v" * 3000)
    db = FakeDatabase(recordings=[_old_recording("r1", f, age_days=1)])
    _enable(db, retention_days=0, min_free_gib=100000.0)
    monkeypatch.setattr(lifecycle, "free_bytes", lambda *a, **k: None)
    stats = lifecycle.purge_once(db)
    assert stats["ran"] is False  # mount hiccup must not look like a full disk
    assert f.is_file()


def test_missing_file_with_unknown_free_is_skipped_not_purged(tmp_path, monkeypatch):
    monkeypatch.setenv("RECORDINGS_ROOT", str(tmp_path))
    gone = tmp_path / "gone.ts"  # never created
    db = FakeDatabase(recordings=[_old_recording("r1", gone)])
    _enable(db, retention_days=30)
    monkeypatch.setattr(lifecycle, "free_bytes", lambda *a, **k: None)
    stats = lifecycle.purge_once(db)
    assert stats["purged"] == 0
    assert stats["skipped"] >= 1
    assert db.recordings.rows[0].get("media_state") is None


def test_keep_original_exempt(tmp_path, monkeypatch):
    monkeypatch.setenv("RECORDINGS_ROOT", str(tmp_path))
    f = tmp_path / "keep.ts"
    f.write_bytes(b"v" * 3000)
    db = FakeDatabase(recordings=[_old_recording("r1", f, keep_original=True)])
    _enable(db, retention_days=30)
    stats = lifecycle.purge_once(db)
    assert stats["purged"] == 0
    assert f.is_file()


def test_completed_both_stages_disabled_is_purgeable(tmp_path, monkeypatch):
    monkeypatch.setenv("RECORDINGS_ROOT", str(tmp_path))
    f = tmp_path / "pure.ts"
    f.write_bytes(b"v" * 3000)
    db = FakeDatabase(recordings=[_old_recording(
        "r1", f, status="completed", asr_enabled=False, llm_enabled=False,
        encode_status="disabled", ocr_state=None, asr_state=None)])
    _enable(db, retention_days=30)
    stats = lifecycle.purge_once(db)
    assert stats["purged"] == 1
    assert not f.exists()


def test_asr_done_llm_disabled_is_purgeable(tmp_path, monkeypatch):
    monkeypatch.setenv("RECORDINGS_ROOT", str(tmp_path))
    f = tmp_path / "asrdone.ts"
    f.write_bytes(b"v" * 3000)
    db = FakeDatabase(recordings=[_old_recording(
        "r1", f, status="asr_done", llm_enabled=False, asr_state="done", encode_status="done")])
    _enable(db, retention_days=30)
    assert lifecycle.purge_once(db)["purged"] == 1


def test_ocr_none_protected_by_aux_pending_until(tmp_path, monkeypatch):
    monkeypatch.setenv("RECORDINGS_ROOT", str(tmp_path))
    f = tmp_path / "ocrpending.ts"
    f.write_bytes(b"v" * 3000)
    db = FakeDatabase(recordings=[_old_recording(
        "r1", f, ocr_state=None, aux_pending_until=datetime.now(UTC) + timedelta(hours=2))])
    _enable(db, retention_days=30)
    assert lifecycle.purge_once(db)["purged"] == 0
    assert f.is_file()


def test_ocr_none_without_aux_is_purgeable_in_core_only(tmp_path, monkeypatch):
    monkeypatch.setenv("RECORDINGS_ROOT", str(tmp_path))
    f = tmp_path / "noocr.ts"
    f.write_bytes(b"v" * 3000)
    db = FakeDatabase(recordings=[_old_recording("r1", f, ocr_state=None)])
    _enable(db, retention_days=30)
    assert lifecycle.purge_once(db)["purged"] == 1


def test_bad_candidate_does_not_abort_pass(tmp_path, monkeypatch):
    monkeypatch.setenv("RECORDINGS_ROOT", str(tmp_path))
    f1, f2 = tmp_path / "a.ts", tmp_path / "b.ts"
    f1.write_bytes(b"a" * 1000)
    f2.write_bytes(b"b" * 1000)
    rid1, rid2 = ObjectId(), ObjectId()
    db = FakeDatabase(recordings=[_old_recording(rid1, f1, age_days=50),
                                  _old_recording(rid2, f2, age_days=40)])
    _enable(db, retention_days=30)

    def flaky_retire(database, paths, root=None):
        if str(f1) in paths:
            raise OSError("simulated concurrent unlink race")
        for p in paths:
            Path(p).unlink(missing_ok=True)
        return True

    monkeypatch.setattr(lifecycle, "retire_files", flaky_retire)
    stats = lifecycle.purge_once(db)
    assert stats["purged"] == 1  # second recording still reclaimed
    assert stats["skipped"] >= 1
    assert f1.is_file() and not f2.exists()
    assert lifecycle.load_state(db).get("total_purged") == 1  # state persisted despite error


def test_draining_gate_blocks_purge(tmp_path, monkeypatch):
    monkeypatch.setenv("RECORDINGS_ROOT", str(tmp_path))
    f = tmp_path / "a.ts"
    f.write_bytes(b"v" * 3000)
    db = FakeDatabase(recordings=[_old_recording("r1", f)],
                      settings=[{"key": "drain:encoder", "value": True}])
    _enable(db, retention_days=30)
    stats = lifecycle.purge_once(db)
    assert stats["ran"] is False
    assert f.is_file()


# --- purged playback fallback gate --------------------------------------------

def test_catchup_fallback_rejects_over_six_hours(monkeypatch):
    monkeypatch.setattr(web_main, "database", FakeDatabase())
    now = datetime.now(UTC)
    rec = {"media_state": "purged", "channel_id": "CCTV-1",
           "start_time": now - timedelta(hours=9), "end_time": now - timedelta(hours=1)}
    assert web_main.catchup_fallback_available(rec) is False


def test_catchup_fallback_requires_purged_and_times(monkeypatch):
    monkeypatch.setattr(web_main, "database", FakeDatabase())
    now = datetime.now(UTC)
    assert web_main.catchup_fallback_available({"media_state": "available"}) is False
    assert web_main.catchup_fallback_available(
        {"media_state": "purged", "channel_id": "CCTV-1", "start_time": now}) is False


def test_media_reference_purged_is_unavailable():
    rec = {"media_state": "purged", "file_path": "/data/recordings/x.mp4", "status": "summarized"}
    assert media_reference(rec, {"offset": 5}) == {"state": "unavailable"}


# --- push web_base_url preservation -------------------------------------------

def test_web_base_url_partial_save_preserves_stored():
    db = FakeDatabase()
    push_settings.save_config(db, "email", {"host": "smtp.example.com", "recipient": "to@example.com"},
                              web_base_url="https://iptv.example.com")
    # A later partial save (no web_base_url) must NOT clear the stored value.
    push_settings.save_config(db, "email", {"host": "smtp2.example.com", "recipient": "to@example.com"})
    assert push_settings.load_config(db)["web_base_url"] == "https://iptv.example.com"
    # An explicit empty string clears it.
    push_settings.save_config(db, "email", {"host": "smtp2.example.com", "recipient": "to@example.com"},
                              web_base_url="")
    assert push_settings.load_config(db)["web_base_url"] == ""


# --- dual-mode rich email -----------------------------------------------------

def _summary(**extra):
    row = {
        "_id": ObjectId(),
        "recording_id": ObjectId(),
        "program_title": "合成新闻",
        "channel_id": "CCTV-1",
        "start_time": datetime(2026, 12, 14, 19, 0, tzinfo=UTC),
        "summary_text": "节目综述。",
        "key_points": ["要点一", "要点二"],
        "entities": ["实体A"],
        "follow_up": "",
    }
    row.update(extra)
    return row


def test_format_summary_hides_empty_follow_up():
    text = providers.format_summary(_summary(follow_up=""))
    assert "跟进" not in text
    text2 = providers.format_summary(_summary(follow_up="明日后续"))
    assert "跟进：明日后续" in text2


def test_format_summary_deep_links():
    s = _summary()
    plain = providers.format_summary(s, "")
    assert "直达链接" not in plain
    linked = providers.format_summary(s, "https://iptv.example.com/")
    assert f"#/summaries?detail={s['_id']}" in linked
    assert f"#/recordings?play={s['recording_id']}" in linked
    html = providers.format_summary_html(s, "https://iptv.example.com")
    assert "查看原文依据与章节" in html
    assert "一键定位回看" in html
    assert "#/summaries?detail=" in html
    no_html = providers.format_summary_html(s, "")
    assert "查看原文依据与章节" not in no_html


def test_format_summary_html_escapes_and_hides_follow_up():
    s = _summary(summary_text="<script>alert(1)</script>", follow_up="")
    html = providers.format_summary_html(s, "")
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html
    assert "跟进" not in html
    html2 = providers.format_summary_html(_summary(follow_up="后续节点"), "")
    assert "跟进：" in html2


class _CapturingSMTP:
    captured: list = []

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def login(self, *args):
        pass

    def send_message(self, message):
        _CapturingSMTP.captured.append(message)


def _email_config():
    return {"host": "smtp.example.com", "port": 465, "username": "u",
            "password": "p", "sender": "from@example.com",
            "recipient": "to@example.com", "use_ssl": True}


def test_send_rich_multipart_alternative(monkeypatch):
    _CapturingSMTP.captured = []
    monkeypatch.setattr(providers.smtplib, "SMTP_SSL", _CapturingSMTP)
    provider = providers.EmailProvider(_email_config(), "https://iptv.example.com")
    assert provider.push_summary(_summary()) is True
    msg = _CapturingSMTP.captured[0]
    assert msg.get_content_type() == "multipart/alternative"
    assert msg.get_body(preferencelist=("plain",)) is not None
    html_part = msg.get_body(preferencelist=("html",))
    assert html_part is not None
    assert "查看原文依据与章节" in html_part.get_content()


def test_send_rich_cid_inline_images(monkeypatch):
    _CapturingSMTP.captured = []
    monkeypatch.setattr(providers.smtplib, "SMTP_SSL", _CapturingSMTP)
    provider = providers.EmailProvider(_email_config())
    html = "<div><img src='cid:shot1'></div>"
    provider.send_rich("测试", "纯文本兜底", html, inline_images=[("shot1", b"\x89PNG-bytes", "png")])
    msg = _CapturingSMTP.captured[0]
    assert msg.get_body(preferencelist=("plain",)).get_content().strip() == "纯文本兜底"
    assert msg.get_body(preferencelist=("html",)) is not None
    related_part = next(p for p in msg.iter_parts() if p.get_content_type() == "multipart/related")
    images = [part for part in related_part.iter_parts() if part.get_content_maintype() == "image"]
    assert len(images) == 1
    assert images[0].get("Content-ID") == "<shot1>"
    assert images[0].get_content_type() == "image/png"


def test_send_rich_plain_only_when_no_html(monkeypatch):
    _CapturingSMTP.captured = []
    monkeypatch.setattr(providers.smtplib, "SMTP_SSL", _CapturingSMTP)
    provider = providers.EmailProvider(_email_config())
    provider.send_rich("测试", "只有纯文本")
    msg = _CapturingSMTP.captured[0]
    assert msg.get_content_type() == "text/plain"


# --- watch search filtering (ReDoS-safe) --------------------------------------

class WatchDB:
    def __init__(self, events):
        self.watch_events = FakeCollection(events)


def _event(term, text, channel="CCTV-1", review="confirmed"):
    return {"_id": ObjectId(), "term": term, "text": text, "channel_id": channel,
            "review_state": review, "first_at": datetime.now(UTC)}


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


def _watch_client(events):
    db = WatchDB(events)
    app = FastAPI()
    app.include_router(watch_router(lambda: db, _serialize, ObjectId))
    return TestClient(app)


def test_watch_events_keyword_filter(monkeypatch):
    monkeypatch.setenv("WATCH_ENABLED", "1")
    client = _watch_client([_event("人工智能", "讨论人工智能发展"), _event("天气", "明日天气")])
    items = client.get("/api/watch/events", params={"q": "人工"}).json()["items"]
    assert len(items) == 1
    assert items[0]["term"] == "人工智能"


def test_watch_events_regex_is_escaped(monkeypatch):
    monkeypatch.setenv("WATCH_ENABLED", "1")
    client = _watch_client([_event("人工智能", "内容"), _event("天气", "内容")])
    # A regex metacharacter query must be treated literally, not as a pattern.
    assert client.get("/api/watch/events", params={"q": ".*"}).json()["items"] == []
    assert client.get("/api/watch/events", params={"q": "人工.*智能"}).json()["items"] == []
    # Unbalanced bracket must not raise (escaped), simply matches nothing.
    assert client.get("/api/watch/events", params={"q": "["}).status_code == 200


def test_watch_events_channel_and_review_filter(monkeypatch):
    monkeypatch.setenv("WATCH_ENABLED", "1")
    client = _watch_client([
        _event("a", "x", channel="CCTV-1", review="confirmed"),
        _event("b", "y", channel="CCTV-2", review="pending"),
        _event("c", "z", channel="CCTV-1", review="pending"),
    ])
    assert len(client.get("/api/watch/events", params={"channel_id": "CCTV-1"}).json()["items"]) == 2
    assert len(client.get("/api/watch/events", params={"review_state": "pending"}).json()["items"]) == 2
    combined = client.get("/api/watch/events",
                          params={"channel_id": "CCTV-1", "review_state": "pending"}).json()["items"]
    assert len(combined) == 1 and combined[0]["term"] == "c"
