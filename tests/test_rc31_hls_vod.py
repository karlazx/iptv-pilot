"""Tests for rc.31 lightweight HLS VOD streaming for unencoded MPEG-TS recordings."""

from __future__ import annotations

import os
import threading
import time
from datetime import UTC, datetime

import pytest

from iptv_pilot.recorder.partials import coverage
from iptv_pilot.web import hls_vod
from iptv_pilot.web.media import (
    MediaNotFoundError,
    MediaPathError,
    MediaPreparationError,
    prune_media_cache,
)


def test_is_ts_media_and_command_flags(tmp_path):
    assert hls_vod.is_ts_media("/data/recordings/a.ts") is True
    assert hls_vod.is_ts_media("/data/recordings/a.M2TS") is True
    assert hls_vod.is_ts_media("/data/recordings/a.mp4") is False
    assert hls_vod.is_ts_media(None) is False

    src = tmp_path / "in.ts"
    job_dir = tmp_path / "out"
    cmd_copy = hls_vod.hls_vod_command("/usr/bin/ffmpeg", src, job_dir, copy_audio=True)
    assert cmd_copy[cmd_copy.index("-c") + 1] == "copy"
    assert "-hls_playlist_type" in cmd_copy and cmd_copy[cmd_copy.index("-hls_playlist_type") + 1] == "event"
    assert "-hls_list_size" in cmd_copy and cmd_copy[cmd_copy.index("-hls_list_size") + 1] == "0"
    assert "independent_segments+temp_file" in cmd_copy

    cmd_aac = hls_vod.hls_vod_command("/usr/bin/ffmpeg", src, job_dir, copy_audio=False)
    assert cmd_aac[cmd_aac.index("-c:v") + 1] == "copy"
    assert cmd_aac[cmd_aac.index("-c:a") + 1] == "aac"


def test_probe_audio_codec_parses_ffmpeg_stderr(tmp_path, monkeypatch):
    def make_runner(stderr_text):
        def _fake_run(*_args, **_kwargs):
            return type("Completed", (), {"stderr": stderr_text, "returncode": 1})()

        return _fake_run

    monkeypatch.setattr(hls_vod.subprocess, "run", make_runner("Stream #0:1[0x101]: Audio: aac (LC), 48000 Hz"))
    assert hls_vod.probe_audio_codec("/usr/bin/ffmpeg", tmp_path / "a.ts") == "aac"

    monkeypatch.setattr(hls_vod.subprocess, "run", make_runner("Stream #0:1[0x101]: Audio: mp2, 48000 Hz"))
    assert hls_vod.probe_audio_codec("/usr/bin/ffmpeg", tmp_path / "a.ts") == "mp2"

    monkeypatch.setattr(hls_vod.subprocess, "run", make_runner("Stream #0:0[0x100]: Video: h264"))
    assert hls_vod.probe_audio_codec("/usr/bin/ffmpeg", tmp_path / "a.ts") is None


def test_ensure_manifest_streams_early_deduplicates_and_reuses_done(tmp_path, monkeypatch):
    rec_root = tmp_path / "recordings"
    cache_dir = tmp_path / "cache"
    rec_root.mkdir()
    src = rec_root / "show.ts"
    src.write_bytes(b"t" * 4096)

    allow_finish = threading.Event()
    calls = []

    monkeypatch.setattr(hls_vod, "_ffmpeg_executable", lambda: "/usr/bin/ffmpeg")
    monkeypatch.setattr(hls_vod, "probe_audio_codec", lambda _exe, _src: "aac")

    def fake_run_once(self, job, command, *, timeout_seconds):
        calls.append(command)
        seg0 = job.job_dir / "seg_00000.ts"
        seg0.write_bytes(b"s" * 4096)
        (job.job_dir / "index.m3u8").write_text(
            "#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-PLAYLIST-TYPE:EVENT\n#EXTINF:4.0,\nseg_00000.ts\n",
            encoding="utf-8",
        )
        allow_finish.wait(timeout=5)
        seg1 = job.job_dir / "seg_00001.ts"
        seg1.write_bytes(b"s" * 4096)
        (job.job_dir / "index.m3u8").write_text(
            "#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-PLAYLIST-TYPE:EVENT\n"
            "#EXTINF:4.0,\nseg_00000.ts\n#EXTINF:4.0,\nseg_00001.ts\n#EXT-X-ENDLIST\n",
            encoding="utf-8",
        )
        return True, ""

    monkeypatch.setattr(hls_vod.HlsVodManager, "_run_ffmpeg_once", fake_run_once)

    manager = hls_vod.HlsVodManager(max_concurrent=2)
    recording = {"file_path": str(src)}

    # First call returns as soon as seg_00000.ts is written (is_complete=False).
    manifest, complete = manager.ensure_manifest(None, "rec-1", recording, rec_root, cache_dir, first_segment_timeout=5.0)
    assert manifest.is_file()
    assert complete is False
    assert len(calls) == 1

    # Second call while still slicing joins the same job without launching another ffmpeg.
    manifest2, complete2 = manager.ensure_manifest(None, "rec-1", recording, rec_root, cache_dir, first_segment_timeout=5.0)
    assert manifest2 == manifest
    assert complete2 is False
    assert len(calls) == 1

    # Segment resolution works and blocks path traversal.
    seg_path = manager.resolve_segment("rec-1", recording, rec_root, cache_dir, "seg_00000.ts")
    assert seg_path.name == "seg_00000.ts"
    with pytest.raises(MediaPathError):
        manager.resolve_segment("rec-1", recording, rec_root, cache_dir, "../index.m3u8")
    with pytest.raises(MediaPathError):
        manager.resolve_segment("rec-1", recording, rec_root, cache_dir, "index.m3u8")
    with pytest.raises(MediaNotFoundError):
        manager.resolve_segment("rec-1", recording, rec_root, cache_dir, "seg_99999.ts")

    # Let background slicing complete -> subsequent call sees is_complete=True and never re-runs ffmpeg.
    allow_finish.set()
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and manager.active_keys():
        time.sleep(0.05)

    manifest3, complete3 = manager.ensure_manifest(None, "rec-1", recording, rec_root, cache_dir, first_segment_timeout=5.0)
    assert manifest3 == manifest
    assert complete3 is True
    assert len(calls) == 1


def test_ensure_manifest_retries_with_aac_when_copy_fails(tmp_path, monkeypatch):
    rec_root = tmp_path / "recordings"
    cache_dir = tmp_path / "cache"
    rec_root.mkdir()
    src = rec_root / "mp2_fallback.ts"
    src.write_bytes(b"t" * 4096)

    attempts = []
    allow_finish = threading.Event()
    monkeypatch.setattr(hls_vod, "_ffmpeg_executable", lambda: "/usr/bin/ffmpeg")
    monkeypatch.setattr(hls_vod, "probe_audio_codec", lambda _exe, _src: "aac")

    def fake_run_once(self, job, command, *, timeout_seconds):
        is_copy = "-c" in command and command[command.index("-c") + 1] == "copy"
        attempts.append("copy" if is_copy else "aac")
        if is_copy:
            return False, "muxing failed in copy mode"
        (job.job_dir / "seg_00000.ts").write_bytes(b"s" * 4096)
        (job.job_dir / "index.m3u8").write_text(
            "#EXTM3U\n#EXTINF:4.0,\nseg_00000.ts\n#EXT-X-ENDLIST\n",
            encoding="utf-8",
        )
        if not allow_finish.wait(timeout=30):
            return False, "Timed out waiting for the first manifest check"
        return True, ""

    monkeypatch.setattr(hls_vod.HlsVodManager, "_run_ffmpeg_once", fake_run_once)

    manager = hls_vod.HlsVodManager()
    recording = {"file_path": str(src)}
    try:
        manifest, complete = manager.ensure_manifest(None, "rec-fb", recording, rec_root, cache_dir)
        assert manifest.is_file()
        assert complete is False
        assert "seg_00000.ts" in manifest.read_text(encoding="utf-8").splitlines()
        segment = manager.resolve_segment("rec-fb", recording, rec_root, cache_dir, "seg_00000.ts")
        assert segment.read_bytes() == b"s" * 4096
        assert attempts == ["copy", "aac"]
    finally:
        allow_finish.set()

    deadline = time.monotonic() + 5.0
    while manager.active_keys() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not manager.active_keys()

    cached, complete = manager.ensure_manifest(None, "rec-fb", recording, rec_root, cache_dir)
    assert cached == manifest
    assert cached.is_file()
    assert complete is True
    assert attempts == ["copy", "aac"]


def test_ensure_manifest_rejects_mp4_source(tmp_path):
    rec_root = tmp_path / "recordings"
    rec_root.mkdir()
    mp4 = rec_root / "done.mp4"
    mp4.write_bytes(b"m" * 2048)

    manager = hls_vod.HlsVodManager()
    with pytest.raises(MediaPreparationError):
        manager.ensure_manifest(None, "rec-mp4", {"file_path": str(mp4)}, rec_root, tmp_path / "cache")


def test_prune_media_cache_evicts_oldest_across_mp4_and_hls_vod_protecting_active(tmp_path):
    cache_dir = tmp_path / "cache"
    vod_root = cache_dir / "hls-vod"
    vod_root.mkdir(parents=True)

    old_mp4 = cache_dir / "old.mp4"
    old_mp4.write_bytes(b"x" * 5000)
    os.utime(old_mp4, (1000, 1000))

    old_vod = vod_root / "old-vod-key"
    old_vod.mkdir()
    (old_vod / "seg_00000.ts").write_bytes(b"y" * 5000)
    os.utime(old_vod, (2000, 2000))

    active_vod = vod_root / "active-vod-key"
    active_vod.mkdir()
    (active_vod / "seg_00000.ts").write_bytes(b"z" * 5000)
    os.utime(active_vod, (1500, 1500))  # Older than old_vod, but protected!

    keep_vod = vod_root / "keep-vod-key"
    keep_vod.mkdir()
    (keep_vod / "seg_00000.ts").write_bytes(b"k" * 5000)
    os.utime(keep_vod, (3000, 3000))

    # Total = 20000, max = 11000 -> must remove old_mp4 (1000) and old_vod (2000), keeping active_vod and keep_vod.
    prune_media_cache(cache_dir, 11000, keep=keep_vod, active_vod_keys={"active-vod-key"})
    assert not old_mp4.exists()
    assert not old_vod.exists()
    assert active_vod.is_dir()
    assert keep_vod.is_dir()


def test_coverage_marks_hls_vod_per_part_without_leaking_path():
    now = datetime.now(UTC)
    row = {
        "partial": True,
        "timeline_origin": now,
        "start_time": now,
        "end_time": now,
        "recording_parts": [
            {"id": "p1", "offset": 0, "duration": 60, "path": "/private/a.ts", "sealed": True},
            {"id": "p2", "offset": 65, "duration": 60, "path": "/private/b.mp4", "sealed": True},
        ],
    }
    cov = coverage(row)
    assert len(cov["parts"]) == 2
    assert "path" not in cov["parts"][0]
    assert cov["parts"][0]["hls_vod"] is True
    assert cov["parts"][1]["hls_vod"] is False
