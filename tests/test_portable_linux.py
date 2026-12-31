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
            }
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
