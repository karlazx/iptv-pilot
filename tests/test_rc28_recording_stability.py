from __future__ import annotations

import copy
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from iptv_pilot.recorder import main as recorder_main
from iptv_pilot.recorder.main import StreamStalledError, _capture_with_ffmpeg
from iptv_pilot.recorder.partials import report_source
from iptv_pilot.settings import load_recording_runtime, load_stream_quality
from iptv_pilot.sources import resolver
from scripts.channels import refresh_stream_quality as rsq


class _FakeCol:
    def __init__(self, docs=None):
        self.docs = [copy.deepcopy(d) for d in (docs or [])]

    def find(self, query=None, projection=None):
        matched = [copy.deepcopy(d) for d in self.docs if self._match(d, query or {})]

        class _Cursor(list):
            def sort(self, field, direction=1):
                if isinstance(field, list):
                    field, direction = field[0]
                return _Cursor(
                    sorted(
                        self,
                        key=lambda x: x.get(field) if x.get(field) is not None else "",
                        reverse=direction < 0,
                    )
                )

            def limit(self, n):
                return _Cursor(self[:n])

        return _Cursor(matched)

    def find_one(self, query=None, projection=None, sort=None):
        rows = list(self.find(query))
        return rows[0] if rows else None

    def count_documents(self, query=None, limit=None):
        n = len(self.find(query))
        return min(n, limit) if limit is not None else n

    def update_one(self, query, update, upsert=False):
        doc = next((d for d in self.docs if self._match(d, query or {})), None)
        upserted_id = None
        if doc is None:
            if not upsert:
                return SimpleNamespace(matched_count=0, upserted_id=None)
            doc = {k: copy.deepcopy(v) for k, v in query.items() if not isinstance(v, dict)}
            if "$setOnInsert" in update:
                doc.update(copy.deepcopy(update["$setOnInsert"]))
            self.docs.append(doc)
            upserted_id = doc.get("_id", "inserted")
        if isinstance(update, list):
            for stage in update:
                if "$set" in stage:
                    for k, v in stage["$set"].items():
                        doc[k] = "completed" if k == "status" and isinstance(v, dict) else copy.deepcopy(v)
            return SimpleNamespace(matched_count=1, upserted_id=upserted_id)
        if "$set" in update:
            doc.update(copy.deepcopy(update["$set"]))
        if "$push" in update:
            for k, v in update["$push"].items():
                doc.setdefault(k, []).append(copy.deepcopy(v))
        if "$inc" in update:
            for k, v in update["$inc"].items():
                doc[k] = doc.get(k, 0) + v
        return SimpleNamespace(matched_count=1, upserted_id=upserted_id)

    @staticmethod
    def _match(doc, query):
        for k, v in query.items():
            if k in ("$or", "$and", "$expr"):
                continue
            if isinstance(v, dict):
                if "$exists" in v:
                    exists = k in doc
                    if exists != bool(v["$exists"]):
                        return False
                if "$ne" in v and doc.get(k) == v["$ne"]:
                    return False
                if "$in" in v and doc.get(k) not in v["$in"]:
                    return False
                if "$not" in v and isinstance(v["$not"], dict) and "$elemMatch" in v["$not"]:
                    needle = v["$not"]["$elemMatch"]
                    if any(all(item.get(nk) == nv for nk, nv in needle.items()) for item in (doc.get(k) or [])):
                        return False
            elif doc.get(k) != v:
                return False
        return True


def test_stream_quality_guardrails_pause_filter_and_serialize(monkeypatch):
    now = datetime.now(UTC)
    db_busy = SimpleNamespace(
        recordings=_FakeCol([{"_id": "r1", "status": "recording"}]),
        channels=_FakeCol([{"_id": "c1", "channel_id": "CH1", "enabled": True, "m3u_url": "http://h/1.m3u8", "source_policy": "auto"}]),
        sources=_FakeCol([{"source_id": "s1", "channel_id": "CH1", "url": "http://h/1.m3u8", "kind": "m3u", "enabled": True, "priority": 0}]),
    )
    called = []
    monkeypatch.setattr(rsq, "assess", lambda url, *_: (called.append(url), {"valid": True, "sustainable": True, "download_ratio": 0.5, "required_mbps": 2.0})[1])
    assert rsq.run_once(2, 5, 3, database=db_busy, pause_during_recording=True) == (0, 0)
    assert called == []

    # Imminent queued recording also defers sweep.
    db_imminent = SimpleNamespace(
        recordings=_FakeCol([{"_id": "r2", "status": "queued", "scheduled_start": now + timedelta(seconds=60), "scheduled_end": now + timedelta(minutes=30)}]),
        channels=db_busy.channels,
        sources=db_busy.sources,
    )
    assert rsq.run_once(2, 5, 3, database=db_imminent, pause_during_recording=True) == (0, 0)
    assert called == []

    # only_auto_channels skips locked_primary; skip_udpxy skips udpxy & multicast proxy URLs.
    db_filter = SimpleNamespace(
        recordings=_FakeCol([]),
        channels=_FakeCol([
            {"_id": "c_lock", "channel_id": "CH_LOCK", "enabled": True, "m3u_url": "http://h/lock.m3u8", "source_policy": "locked_primary"},
            {"_id": "c_auto", "channel_id": "CH_AUTO", "enabled": True, "m3u_url": "http://h/auto.m3u8", "source_policy": "auto"},
        ]),
        sources=_FakeCol([
            {"source_id": "s_lock", "channel_id": "CH_LOCK", "url": "http://h/lock.m3u8", "kind": "m3u", "enabled": True, "priority": 0},
            {"source_id": "s_udp", "channel_id": "CH_AUTO", "url": "http://192.0.2.1:8080/hls/239.0.0.1:5000/index.m3u8", "kind": "m3u", "enabled": True, "priority": 0},
            {"source_id": "s_ok", "channel_id": "CH_AUTO", "url": "http://example.test/ok.m3u8", "kind": "m3u", "enabled": True, "priority": 1},
        ]),
    )
    checked, _ = rsq.run_once(2, 5, 3, database=db_filter, only_auto_channels=True, skip_udpxy=True, per_host_delay_seconds=0)
    assert checked == 1
    assert called == ["http://example.test/ok.m3u8"]


def test_stream_quality_per_host_rate_limiter_serializes_same_host(monkeypatch):
    active_by_host: dict[str, int] = {}
    max_concurrent: dict[str, int] = {}
    guard = threading.Lock()

    def slow_assess(url, *_args):
        host = url.split("/")[2]
        with guard:
            active_by_host[host] = active_by_host.get(host, 0) + 1
            max_concurrent[host] = max(max_concurrent.get(host, 0), active_by_host[host])
        time.sleep(0.05)
        with guard:
            active_by_host[host] -= 1
        return {"valid": True, "sustainable": True, "download_ratio": 0.4, "required_mbps": 2.0}

    monkeypatch.setattr(rsq, "assess", slow_assess)
    db = SimpleNamespace(
        recordings=_FakeCol([]),
        channels=_FakeCol([
            {"_id": f"c{i}", "channel_id": f"CH{i}", "enabled": True, "m3u_url": f"http://same.test/{i}.m3u8", "source_policy": "auto"}
            for i in range(4)
        ]),
        sources=_FakeCol([
            {"source_id": f"s{i}", "channel_id": f"CH{i}", "url": f"http://same.test/{i}.m3u8", "kind": "m3u", "enabled": True, "priority": 0}
            for i in range(4)
        ]),
    )
    checked, _ = rsq.run_once(1, 5, workers=4, database=db, only_auto_channels=True, skip_udpxy=True, per_host_delay_seconds=0.01)
    assert checked == 4
    assert max_concurrent["same.test"] == 1


def test_source_cooldown_prevents_short_recording_whitewash_and_backs_off():
    db = SimpleNamespace(
        settings=_FakeCol([]),
        source_recording_events=_FakeCol([]),
        sources=_FakeCol([
            {"source_id": "s1", "channel_id": "CCTV-1", "url": "http://bad", "enabled": True, "priority": 0},
            {"source_id": "s2", "channel_id": "CCTV-1", "url": "http://good", "enabled": True, "priority": 1},
        ]),
    )
    # Two distinct in-place failures on the same claim should both be counted when attempt_key differs.
    report_source(db, {"_id": "rec1", "claim_id": "c1", "source_id": "s1"}, False, attempt_key="interrupted")
    report_source(db, {"_id": "rec1", "claim_id": "c1", "source_id": "s1"}, False, attempt_key="interrupted:1")
    s1 = db.sources.find_one({"source_id": "s1"})
    first_cooldown = s1["early_exit_cooldown_until"]
    assert first_cooldown is not None
    assert s1["recording_health"]["attempts"] == 2
    assert s1["early_exit_streak"] == 2

    # A 60-second short programme succeeding must NOT clear the cooldown.
    report_source(db, {"_id": "rec_short", "claim_id": "c2", "source_id": "s1"}, True, duration=60)
    s1 = db.sources.find_one({"source_id": "s1"})
    assert s1["early_exit_cooldown_until"] == first_cooldown

    # A 3rd failure escalates cooldown via stepped backoff.
    report_source(db, {"_id": "rec3", "claim_id": "c3", "source_id": "s1"}, False)
    s1 = db.sources.find_one({"source_id": "s1"})
    assert s1["early_exit_cooldown_until"] >= first_cooldown

    # A sustained >= 300s recording success clears cooldown and streak.
    report_source(db, {"_id": "rec_long", "claim_id": "c4", "source_id": "s1"}, True, duration=600)
    s1 = db.sources.find_one({"source_id": "s1"})
    assert s1["early_exit_cooldown_until"] is None
    assert s1["early_exit_streak"] == 0


def test_resolver_demotes_low_health_source_even_after_cooldown_expires():
    expired = datetime.now(UTC) - timedelta(hours=1)
    db = SimpleNamespace(
        settings=_FakeCol([]),
        sources=_FakeCol([
            {
                "source_id": "s_flaky",
                "channel_id": "CCTV-2",
                "url": "http://flaky",
                "enabled": True,
                "priority": 0,
                "early_exit_cooldown_until": expired,
                "recording_health": {"attempts": 20, "failures": 13, "score": 35},
            },
            {
                "source_id": "s_healthy",
                "channel_id": "CCTV-2",
                "url": "http://healthy",
                "enabled": True,
                "priority": 1,
                "recording_health": {"attempts": 8, "failures": 0, "score": 100},
            },
        ]),
    )
    ch_locked = {"channel_id": "CCTV-2", "active_source_id": "s_flaky", "source_policy": "locked_primary"}
    assert resolver.resolve_recording_source(db, ch_locked)["source_id"] == "s_healthy"
    assert [s["source_id"] for s in resolver.recording_candidates(db, ch_locked)] == ["s_healthy", "s_flaky"]

    # Manual policy still strictly respects pinned source.
    ch_manual = {"channel_id": "CCTV-2", "preferred_source_id": "s_flaky", "active_source_id": "s_flaky", "source_policy": "manual"}
    assert resolver.resolve_recording_source(db, ch_manual)["source_id"] == "s_flaky"


def test_ffmpeg_stall_watchdog_and_wall_clock_graceful_stop(monkeypatch, tmp_path):
    monkeypatch.setattr(recorder_main, "_ffmpeg_executable", lambda: "ffmpeg")
    monkeypatch.setattr(recorder_main, "_CAPTURE_POLL_SECONDS", 0.02)

    class HangingProc:
        def __init__(self):
            self.rc = None
            self.signals = []

        def poll(self):
            return self.rc

        def send_signal(self, sig):
            self.signals.append(sig)
            self.rc = 0

        def terminate(self):
            self.signals.append("terminate")
            self.rc = 0

        def kill(self):
            self.signals.append("kill")
            self.rc = -9

        def wait(self, timeout=None):
            return self.rc

    # 1. Stall detection when output stops growing.
    proc_stall = HangingProc()
    out_stall = tmp_path / "stall.ts"
    out_stall.write_bytes(b"initial")
    monkeypatch.setattr(recorder_main.subprocess, "Popen", lambda *a, **kw: proc_stall)
    with pytest.raises(StreamStalledError, match="stalled"):
        _capture_with_ffmpeg("http://example.test/stall.m3u8", out_stall, 60, stall_timeout=0.08, wall_clock_grace=10)
    assert proc_stall.signals

    # 2. Wall-clock deadline gracefully stops ffmpeg when stream keeps growing past duration.
    proc_wall = HangingProc()
    out_wall = tmp_path / "wall.ts"
    out_wall.write_bytes(b"0")

    def growing_popen(*_a, **_kw):
        def writer():
            for _ in range(15):
                if proc_wall.rc is not None:
                    break
                with out_wall.open("ab") as fh:
                    fh.write(b"12345678")
                time.sleep(0.02)

        threading.Thread(target=writer, daemon=True).start()
        return proc_wall

    monkeypatch.setattr(recorder_main.subprocess, "Popen", growing_popen)
    _capture_with_ffmpeg("http://example.test/pts-jump.m3u8", out_wall, 1, stall_timeout=5.0, wall_clock_grace=0.0)
    assert proc_wall.signals
    assert out_wall.stat().st_size > 1


@pytest.mark.parametrize("scenario", ["split", "early_eof", "lost_head", "full", "padding"])
def test_process_recording_capture_coverage(tmp_path, monkeypatch, scenario):
    now = datetime.now(UTC)
    rec = {
        "_id": "rec_multi",
        "claim_id": "claim_multi",
        "channel_id": "CCTV-1",
        "program_title": "MorningNews",
        "start_time": now,
        "scheduled_start": now,
        "scheduled_end": now + timedelta(minutes=60),
        "end_time": now + timedelta(minutes=60),
        "asr_enabled": False,
        "source_id": "s1",
        "source_url": "http://s1",
        "source_kind": "udpxy",
    }
    db = SimpleNamespace(
        settings=_FakeCol([]),
        subscriptions=_FakeCol([]),
        channels=_FakeCol([{"channel_id": "CCTV-1", "enabled": True}]),
        sources=_FakeCol([
            {"source_id": "s1", "channel_id": "CCTV-1", "url": "http://s1", "enabled": True, "priority": 0},
            {"source_id": "s2", "channel_id": "CCTV-1", "url": "http://s2", "enabled": True, "priority": 1},
        ]),
        recordings=_FakeCol([rec]),
        source_recording_events=_FakeCol([]),
    )

    monkeypatch.setattr(recorder_main, "RECORDING_ROOT", tmp_path)
    monkeypatch.setattr(recorder_main, "IN_PLACE_RETRY_DELAY", 0)
    monkeypatch.setattr(recorder_main, "IN_PLACE_SWITCH_DELAY", 0)
    monkeypatch.setenv("RECORDINGS_ROOT", str(tmp_path))
    monkeypatch.setenv("RECORDING_SOURCE_RETRIES", "0")
    monkeypatch.setenv("RECORDING_MIN_BYTES", "10")
    monkeypatch.setenv("RECORDING_PARTIAL_MIN_BYTES", "10")
    monkeypatch.setenv("RECORDING_PARTIAL_MIN_SECONDS", "5")

    clock = [now]

    class FakeClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0]

    monkeypatch.setattr(recorder_main, "datetime", FakeClock)
    if scenario == "padding":
        rec["end_time"] -= timedelta(seconds=360)
    durations = {
        "split": [2400.0, 1190.0],
        "early_eof": [3240.0],
        "lost_head": [1195.0],
        "full": [3600.0],
        "padding": [3240.0],
    }
    probed_durations = iter(durations[scenario])
    monkeypatch.setattr(recorder_main, "probe_media_duration", lambda path: next(probed_durations, durations[scenario][-1]))

    def fake_capture(url, output_path: Path, scheduled_end, on_partial=None):
        if url == "http://s1" and scenario in {"split", "lost_head"}:
            output_path.write_bytes(b"a" * (2000 if scenario == "split" else 1))
            clock[0] = now + timedelta(seconds=2405)
            raise StreamStalledError("stalled on s1")
        output_path.write_bytes(b"b" * 1000)
        clock[0] = now + timedelta(seconds=3600)
        return "ffmpeg"

    monkeypatch.setattr(recorder_main, "capture_stream", fake_capture)
    recorder_main.process_recording(db, rec)
    saved = db.recordings.find_one({"_id": "rec_multi"})
    assert saved["status"] == "completed"
    incomplete = scenario in {"split", "early_eof", "lost_head"}
    assert saved["partial"] is incomplete
    assert saved["capture_state"] == ("partial" if incomplete else "completed")
    if scenario != "split":
        assert saved["missing_head_seconds"] == (2405 if scenario == "lost_head" else 0)
        assert saved["duration_sec"] == durations[scenario][0]
        return
    assert saved["parts_count"] == 2
    assert saved["duration_sec"] == 3590
    assert saved["size_bytes"] == 3000
    assert saved["coverage_ratio"] >= 0.99


def test_rc28_settings_defaults_and_clamping():
    db = SimpleNamespace(settings=_FakeCol([]))
    sq = load_stream_quality(db)
    assert sq["enabled"] is True
    assert sq["pause_during_recording"] is True
    assert sq["only_auto_channels"] is True
    assert sq["skip_udpxy"] is True
    assert sq["per_host_delay_seconds"] == 2.0

    rt = load_recording_runtime(db)
    assert rt["source_early_exit_cooldown_minutes"] == 120
    assert rt["source_cooldown_clear_min_seconds"] == 300
    assert rt["source_min_health_score"] == 70
    assert rt["capture_stall_timeout_seconds"] == 45
