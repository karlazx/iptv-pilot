"""Tests for VAAPI hardware encoding, schedule windows, throttling, and anti-bloat."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from iptv_pilot.common.runtime import pipeline_status
from iptv_pilot.recorder import encoder
from iptv_pilot.recorder.encoding import (
    defaults,
    encode_window_label,
    in_encode_window,
    load_settings,
    save_settings,
)


class FakeCollection:
    def __init__(self, rows=None):
        self.rows = list(rows or [])

    def find_one(self, query=None, *_args, **_kwargs):
        query = query or {}
        for row in self.rows:
            if _matches(row, query):
                return row
        return None

    def find(self, query=None, *_args, **_kwargs):
        query = query or {}
        return _FakeCursor([row for row in self.rows if _matches(row, query)])

    def count_documents(self, query=None):
        return len(self.find(query))

    def update_one(self, query, update, upsert=False):
        row = self.find_one(query)
        if row is None:
            if not upsert:
                return type("Result", (), {"matched_count": 0})()
            row = {k: v for k, v in query.items() if not k.startswith("$")}
            self.rows.append(row)
        if isinstance(update, dict) and "$set" in update:
            row.update(update["$set"])
        return type("Result", (), {"matched_count": 1})()


class _FakeCursor(list):
    def sort(self, *_args, **_kwargs):
        return self

    def limit(self, n):
        return _FakeCursor(self[:n])


def _matches(row: dict, query: dict) -> bool:
    for key, cond in query.items():
        if key == "$or":
            if not any(_matches(row, sub) for sub in cond):
                return False
            continue
        val = row.get(key)
        if isinstance(cond, dict):
            for op, expected in cond.items():
                if op == "$in" and val not in expected:
                    return False
                if op == "$nin" and val in expected:
                    return False
                if op == "$ne" and val == expected:
                    return False
                if op == "$type" and expected == "date" and not isinstance(val, datetime):
                    return False
        elif val != cond:
            return False
    return True


class FakeDatabase:
    def __init__(self, settings=None, recordings=None):
        self.settings = FakeCollection(settings)
        self.recordings = FakeCollection(recordings)
        self.live_chunks = FakeCollection()


def test_encoding_defaults_and_partial_save(monkeypatch):
    for var in (
        "RECORDING_ENCODE_BACKEND",
        "RECORDING_ENCODE_SCHEDULE_ENABLED",
        "RECORDING_ENCODE_SCHEDULE_START",
        "RECORDING_ENCODE_SCHEDULE_END",
        "RECORDING_ENCODE_CPU_THREADS",
        "RECORDING_ENCODE_NICE",
        "RECORDING_ENCODE_SKIP_IF_LARGER",
    ):
        monkeypatch.delenv(var, raising=False)
    base = defaults()
    assert base["backend"] == "auto"
    assert base["schedule_enabled"] is False
    assert base["schedule_start"] == "01:00"
    assert base["schedule_end"] == "06:30"
    assert base["cpu_threads"] == 2
    assert base["nice"] == 15
    assert base["skip_if_larger"] is True

    db = FakeDatabase()
    saved = save_settings(
        db,
        {
            "backend": "vaapi",
            "schedule_enabled": True,
            "schedule_start": "1:05",
            "schedule_end": "06:30",
            "cpu_threads": 99,
            "nice": 99,
            "skip_if_larger": False,
        },
    )
    assert saved["backend"] == "vaapi"
    assert saved["schedule_enabled"] is True
    assert saved["schedule_start"] == "01:05"
    assert saved["cpu_threads"] == 16
    assert saved["nice"] == 19
    assert saved["skip_if_larger"] is False

    # Partial update preserves previously saved schedule/backend fields.
    updated = save_settings(db, {"crf": 24, "schedule_start": "99:99"})
    assert updated["crf"] == 24
    assert updated["backend"] == "vaapi"
    assert updated["schedule_start"] == "01:05"
    assert load_settings(db) == updated


def test_in_encode_window_regular_and_overnight():
    always = {"schedule_enabled": False, "schedule_start": "01:00", "schedule_end": "06:30"}
    assert in_encode_window(always, datetime(2026, 12, 2, 22, 30)) is True

    night = {"schedule_enabled": True, "schedule_start": "01:00", "schedule_end": "06:30"}
    assert encode_window_label(night) == "01:00–06:30"
    assert in_encode_window(night, datetime(2026, 12, 2, 0, 59)) is False
    assert in_encode_window(night, datetime(2026, 12, 2, 1, 0)) is True
    assert in_encode_window(night, datetime(2026, 12, 2, 4, 15)) is True
    assert in_encode_window(night, datetime(2026, 12, 2, 6, 30)) is False
    assert in_encode_window(night, datetime(2026, 12, 2, 22, 40)) is False

    overnight = {"schedule_enabled": True, "schedule_start": "23:00", "schedule_end": "06:30"}
    assert in_encode_window(overnight, datetime(2026, 12, 2, 22, 59)) is False
    assert in_encode_window(overnight, datetime(2026, 12, 2, 23, 0)) is True
    assert in_encode_window(overnight, datetime(2026, 12, 3, 2, 0)) is True
    assert in_encode_window(overnight, datetime(2026, 12, 3, 6, 30)) is False

    equal = {"schedule_enabled": True, "schedule_start": "02:00", "schedule_end": "02:00"}
    assert in_encode_window(equal, datetime(2026, 12, 2, 15, 0)) is True


def test_encode_commands_vaapi_and_bounded_cpu_threads(monkeypatch):
    monkeypatch.setenv("FFMPEG_BIN", "/usr/bin/ffmpeg")
    src, dst = Path("/r/in.ts"), Path("/r/out.mp4")

    cmd_vaapi = encoder.encode_command(
        src, dst, {"height": 720, "crf": 26, "vaapi_device": "/dev/dri/renderD128"}, mode="vaapi_full"
    )
    assert cmd_vaapi[0] == "/usr/bin/ffmpeg"
    assert "-hwaccel" in cmd_vaapi and cmd_vaapi[cmd_vaapi.index("-hwaccel") + 1] == "vaapi"
    assert "scale_vaapi=w=-2:h=min(720\\,ih):format=nv12" in cmd_vaapi
    assert cmd_vaapi[cmd_vaapi.index("-c:v") + 1] == "h264_vaapi"
    assert cmd_vaapi[cmd_vaapi.index("-rc_mode") + 1] == "CQP"
    assert cmd_vaapi[cmd_vaapi.index("-qp") + 1] == "26"

    cmd_vaapi_native = encoder.encode_command(src, dst, {"height": 0, "crf": 24}, mode="vaapi_full")
    assert "scale_vaapi=format=nv12" in cmd_vaapi_native

    cmd_swdec = encoder.encode_command(
        src, dst, {"height": 720, "crf": 26, "cpu_threads": 2}, mode="vaapi_swdec"
    )
    assert "-vaapi_device" in cmd_swdec
    assert "format=nv12,hwupload,scale_vaapi=w=-2:h=min(720\\,ih):format=nv12" in cmd_swdec
    assert cmd_swdec[cmd_swdec.index("-threads") + 1] == "2"

    cmd_cpu = encoder.encode_command(
        src, dst, {"height": 720, "crf": 26, "preset": "veryfast", "cpu_threads": 2}, mode="cpu"
    )
    i_idx = cmd_cpu.index("-i")
    cv_idx = cmd_cpu.index("-c:v")
    thread_indices = [idx for idx, token in enumerate(cmd_cpu) if token == "-threads"]
    assert len(thread_indices) == 2
    assert thread_indices[0] < i_idx
    assert thread_indices[1] > cv_idx
    assert cmd_cpu[thread_indices[1] + 1] == "2"

    cmd_cpu_unlimited = encoder.encode_command(
        src, dst, {"height": 720, "crf": 26, "cpu_threads": 0}, mode="cpu"
    )
    assert "-threads" not in cmd_cpu_unlimited


def test_resolve_modes_and_three_tier_fallback(tmp_path, monkeypatch):
    monkeypatch.setenv("FFMPEG_BIN", "/usr/bin/ffmpeg")
    monkeypatch.setattr(encoder, "_vaapi_available", lambda _exe, _dev: True)
    assert encoder.resolve_encode_modes({"backend": "auto"}) == ["vaapi_full", "vaapi_swdec", "cpu"]
    assert encoder.resolve_encode_modes({"backend": "cpu"}) == ["cpu"]

    monkeypatch.setattr(encoder, "_vaapi_available", lambda _exe, _dev: False)
    assert encoder.resolve_encode_modes({"backend": "auto"}) == ["cpu"]
    assert encoder.resolve_encode_modes({"backend": "vaapi"}) == ["cpu"]

    monkeypatch.setattr(encoder, "_vaapi_available", lambda _exe, _dev: True)
    attempted = []

    def fake_run(command, *, timeout, nice_value):
        if "-hwaccel" in command:
            attempted.append("vaapi_full")
            raise RuntimeError("hwdec unsupported")
        if "-vaapi_device" in command:
            attempted.append("vaapi_swdec")
            raise RuntimeError("vaapi enc error")
        attempted.append("cpu")
        Path(command[-1]).write_bytes(b"mp4data")

    monkeypatch.setattr(encoder, "_run_ffmpeg", fake_run)
    used = encoder._run_with_fallback(
        "rec-1",
        tmp_path / "in.ts",
        tmp_path / "in.encoding.mp4",
        {"backend": "auto", "height": 720, "crf": 26, "cpu_threads": 2, "nice": 15},
        timeout=600,
    )
    assert attempted == ["vaapi_full", "vaapi_swdec", "cpu"]
    assert used == "cpu"


def test_anti_bloat_remux_and_skip(tmp_path, monkeypatch):
    monkeypatch.setenv("FFMPEG_BIN", "/usr/bin/ffmpeg")
    monkeypatch.setattr(encoder, "_vaapi_available", lambda _exe, _dev: False)
    monkeypatch.setattr(encoder, "probe_duration", lambda _path: 100.0)
    monkeypatch.setattr(encoder, "duration_tolerance", lambda _db=None: 0.95)

    # Case 1: Transcoded file is larger, remux is smaller -> publish remuxed MP4.
    src1 = tmp_path / "small1.ts"
    src1.write_bytes(b"x" * 10_000)
    db1 = FakeDatabase(
        recordings=[{"_id": "r1", "file_path": str(src1), "encode_claim_id": "c1", "duration_sec": 100}]
    )

    def fake_run_remux_wins(command, *, timeout, nice_value):
        out = Path(command[-1])
        if "-c:v" in command and command[command.index("-c:v") + 1] == "copy":
            out.write_bytes(b"y" * 6_000)
        else:
            out.write_bytes(b"z" * 15_000)

    monkeypatch.setattr(encoder, "_run_ffmpeg", fake_run_remux_wins)
    encoder._encode_recording(db1, db1.recordings.rows[0], {"height": 720, "crf": 26, "skip_if_larger": True})
    row1 = db1.recordings.rows[0]
    assert row1["encode_status"] == "done"
    assert row1["encode_backend_used"] == "remux_smaller"
    assert row1["encoded_size_bytes"] == 6_000
    assert Path(row1["file_path"]).suffix == ".mp4"

    # Case 2: Both transcode and remux are larger -> skip and keep original TS untouched.
    src2 = tmp_path / "small2.ts"
    src2.write_bytes(b"x" * 10_000)
    db2 = FakeDatabase(
        recordings=[{"_id": "r2", "file_path": str(src2), "encode_claim_id": "c2", "duration_sec": 100}]
    )

    def fake_run_always_larger(command, *, timeout, nice_value):
        Path(command[-1]).write_bytes(b"z" * 15_000)

    monkeypatch.setattr(encoder, "_run_ffmpeg", fake_run_always_larger)
    encoder._encode_recording(db2, db2.recordings.rows[0], {"height": 720, "crf": 26, "skip_if_larger": True})
    row2 = db2.recordings.rows[0]
    assert row2["encode_status"] == "skipped"
    assert row2["encode_reason"] == "encoded_larger_than_source"
    assert row2["keep_original"] is True
    assert row2["file_path"] == str(src2)
    assert src2.is_file()
    assert not src2.with_suffix(".mp4").exists()


def test_run_once_respects_schedule_window(monkeypatch):
    claimed = []
    db = FakeDatabase(
        settings=[
            {
                "key": "recording_encode",
                "value": {
                    "enabled": True,
                    "schedule_enabled": True,
                    "schedule_start": "01:00",
                    "schedule_end": "06:30",
                },
            }
        ]
    )
    monkeypatch.setattr(encoder, "reap_originals", lambda _db: 0)
    monkeypatch.setattr(encoder, "claim_job", lambda _db: claimed.append(True) or None)

    assert encoder.run_once(db, now=datetime(2026, 12, 2, 22, 0)) is False
    assert claimed == []

    assert encoder.run_once(db, now=datetime(2026, 12, 2, 2, 30)) is False
    assert claimed == [True]


def test_pipeline_status_does_not_flag_stalled_outside_encode_window(monkeypatch):
    # Use local timezone-aware timestamps so pipeline_status and in_encode_window agree.
    local_tz = datetime.now().astimezone().tzinfo
    daytime = datetime(2026, 12, 2, 14, 0, tzinfo=local_tz).astimezone(UTC)
    in_window = datetime(2026, 12, 2, 3, 0, tzinfo=local_tz).astimezone(UTC)

    db = FakeDatabase(
        settings=[
            {
                "key": "recording_encode",
                "value": {
                    "enabled": True,
                    "schedule_enabled": True,
                    "schedule_start": "01:00",
                    "schedule_end": "06:30",
                },
            }
        ],
        recordings=[
            {
                "_id": "rec-wait",
                "status": "summarized",
                "encode_status": "pending",
                "completed_at": daytime - timedelta(hours=3),
                "next_encode_attempt_at": None,
            }
        ],
    )
    status_day = pipeline_status(db, now=daytime)
    assert status_day["encoder"]["pending"] == 1
    assert status_day["encoder"]["window_deferred"] is True
    assert status_day["encoder"]["window_label"] == "01:00–06:30"
    assert status_day["encoder"]["stalled"] is False

    # Inside the window, a 3-hour-old waiting job still triggers stalled warning.
    db.recordings.rows[0]["completed_at"] = in_window - timedelta(hours=3)
    status_night = pipeline_status(db, now=in_window)
    assert status_night["encoder"]["window_deferred"] is False
    assert status_night["encoder"]["stalled"] is True
