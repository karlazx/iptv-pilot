from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from iptv_pilot.scheduler.rules import occurrences
from iptv_pilot.web.main import SubscriptionCreate
from scripts.smoke import portable_linux as smoke


@pytest.mark.parametrize("missing_stage", [False, True])
def test_scheduled_capture_crosses_midnight(monkeypatch, missing_stage):
    now = datetime(2026, 1, 4, 23, 59, 59, tzinfo=UTC)
    start = datetime(2026, 1, 5, 0, 3, tzinfo=UTC)
    statuses = iter(
        ["queued", "completed"] if missing_stage else ["queued", "recording", "completed"]
    )

    def api(path, body=None):
        if path == "/api/subscriptions":
            sub = SubscriptionCreate.model_validate(body).model_dump()
            assert sub["capture_policy"] == "live_only" and sub["enabled"]
            assert not any(
                sub[key]
                for key in ("asr_enabled", "live_asr_enabled", "llm_enabled", "push_enabled")
            )
            (event,) = occurrences(sub, now, now + timedelta(minutes=15))
            assert event["start_time"] == start
            assert event["end_time"] == start + timedelta(seconds=60)
            return {"_id": "schedule"}
        assert path == "/api/recordings"
        other = dict(subscription_id="schedule", status="queued")
        return [
            dict(other, start_time=(start + timedelta(days=7)).isoformat()),
            dict(other, start_time=(start - timedelta(days=7)).isoformat()),
            {
                "_id": "capture",
                "channel_id": "test",
                "subscription_id": "schedule",
                "schedule_kind": "channel_schedule",
                "capture_mode": "live",
                "start_time": start.astimezone(timezone(timedelta(hours=8))).isoformat(),
                "status": next(statuses),
            },
        ]

    monkeypatch.setattr(smoke, "api", api)
    monkeypatch.setattr(
        smoke, "datetime", SimpleNamespace(now=lambda tz: now, fromisoformat=datetime.fromisoformat)
    )
    monkeypatch.setattr(smoke, "time", SimpleNamespace(monotonic=lambda: 0, sleep=lambda _: None))
    if missing_stage:
        with pytest.raises(SystemExit, match="capture stage"):
            smoke.schedule_recording()
    else:
        assert smoke.schedule_recording() == "capture"


@pytest.mark.parametrize(
    "field,value", [("partial", True), ("capture_state", "partial"), ("media_state", "purged")]
)
def test_completed_alone_is_insufficient(monkeypatch, field, value):
    mark = {"item_id": "a" * 24, "item_type": "recording", "note": "keep"}
    row = dict(
        status="completed", capture_state="completed", partial=False, media_state="available"
    )
    row[field] = value
    monkeypatch.setattr(
        smoke, "api", lambda path: [mark] if path == "/api/bookmarks" else {"recording": row}
    )
    with pytest.raises(SystemExit, match="Partial recording|Recording unavailable"):
        smoke.playback(mark)


def test_failure_messages_exclude_response_and_process_output(monkeypatch):
    import io
    import subprocess
    from urllib.error import HTTPError

    def reject(*args, **kwargs):
        raise HTTPError("fixture", 422, "private fixture", {}, io.BytesIO(b"private body"))

    def fail(*args, **kwargs):
        raise subprocess.CalledProcessError(1, args, stderr=b"private fixture")

    monkeypatch.setattr(smoke, "urlopen", reject)
    monkeypatch.setattr(smoke.subprocess, "run", fail)
    with pytest.raises(SystemExit) as http:
        smoke.api("/api/subscriptions", {"name": "private fixture"})
    assert str(http.value) == "POST /api/subscriptions: HTTP 422"
    with pytest.raises(SystemExit) as process:
        smoke.launch("upgrade", smoke.TARGET)
    assert str(process.value) == "./iptv-pilot.sh upgrade: exit 1"


def test_web_ffmpeg_diagnostics_distinguish_lookup_and_http(monkeypatch, capsys):
    import subprocess

    calls = []

    def execute(args, **kwargs):
        calls.append(args)
        if len(calls) == 1:
            return SimpleNamespace(stdout=b"/private-fixture/imageio_ffmpeg/ffmpeg")
        assert "ffmpeg_environment" in args[args.index("-c") + 1]
        url = args[args.index("-i") + 1]
        if "localhost" in url:
            raise subprocess.CalledProcessError(139, args, stderr=b"private-fixture")
        assert url.startswith("http://127.0.0.1:8080/")
        return SimpleNamespace(stdout=b"\xff\xd8")

    monkeypatch.setattr(smoke.subprocess, "run", execute)
    smoke.diagnose_web_ffmpeg("/private-fixture")
    output = capsys.readouterr().out
    assert "lookup passed" in output and "127.0.0.1 decoded" in output
    assert "localhost docker exec: exit 139" in output
    assert "private-fixture" not in output

    def fail_lookup(args, **kwargs):
        raise subprocess.CalledProcessError(1, args, stderr=b"private-fixture")

    monkeypatch.setattr(smoke.subprocess, "run", fail_lookup)
    smoke.diagnose_web_ffmpeg("/private-fixture")
    output = capsys.readouterr().out
    assert "lookup: docker exec: exit 1" in output
    assert "HTTP" not in output and "private-fixture" not in output


@pytest.mark.parametrize("duration", [8, 3])
def test_runner_seeks_real_remuxed_video_over_http(tmp_path, duration):
    import socket
    import subprocess
    import threading
    import time

    import uvicorn
    from fastapi import FastAPI
    from starlette.responses import FileResponse

    from iptv_pilot.common.ffmpeg import ffmpeg_environment
    from iptv_pilot.web.media import prepare_browser_media

    pytest.importorskip("av")
    ffmpeg = pytest.importorskip("imageio_ffmpeg").get_ffmpeg_exe()
    source = tmp_path / "synthetic.ts"
    subprocess.run(
        [
            ffmpeg,
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=160x90:rate=10",
            "-t",
            str(duration),
            "-c:v",
            "libx264",
            "-g",
            "20",
            str(source),
        ],
        check=True,
        env=ffmpeg_environment(ffmpeg),
        timeout=30,
        capture_output=True,
    )
    asset = prepare_browser_media(
        "fixture", {"file_path": str(source)}, tmp_path, tmp_path / "cache"
    )
    assert asset.generated
    app = FastAPI()
    ranges = []

    @app.get("/api/recordings/fixture/play")
    def play():
        return FileResponse(asset.path, media_type=asset.media_type)

    @app.middleware("http")
    async def observe(request, call_next):
        ranges.append(request.headers.get("range"))
        return await call_next(request)

    server = uvicorn.Server(
        uvicorn.Config(app, lifespan="off", ws="none", access_log=False, log_level="error")
    )
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            assert server.started
            url = f"http://127.0.0.1:{sock.getsockname()[1]}/api/recordings/fixture/play"
            if duration < 5:
                with pytest.raises(SystemExit, match="No decoded video frame"):
                    smoke.check_playback(url)
            else:
                smoke.check_playback(url)
            assert ranges[0] == "bytes=4096-5119" and len(ranges) >= 2
        finally:
            server.should_exit = True
            thread.join(timeout=10)


def test_snapshot_checks_digest_and_recording(tmp_path, monkeypatch):
    import gzip
    import hashlib

    monkeypatch.chdir(tmp_path)
    snapshot = tmp_path / ".portable-history" / "pre-upgrade"
    snapshot.mkdir(parents=True)
    (snapshot.parent / "latest").write_text(snapshot.name)
    path = tmp_path / "data/portable/backup/iptv_20260101_000000.archive.gz"
    path.parent.mkdir(parents=True)
    rid = "ab" * 12
    path.write_bytes(gzip.compress(bytes.fromhex(rid)))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    (snapshot / "backup.meta").write_text(
        f"BACKUP_STATUS=attached\nBACKUP_ARCHIVE={path.name}\nBACKUP_SHA256={digest}\n"
    )
    smoke.verify_backup(rid)
    with pytest.raises(SystemExit, match="missing from backup"):
        smoke.verify_backup("cd" * 12)
    path.write_bytes(gzip.compress(b"changed"))
    with pytest.raises(SystemExit, match="digest mismatch"):
        smoke.verify_backup(rid)
