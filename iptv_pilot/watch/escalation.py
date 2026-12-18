"""Watch -> Catchup escalation: one idempotent enqueue path shared by web and background.

The same window validation and queueing used by ``POST /api/catchup/recordings``
lives here so the automatic escalation policy (``auto_catchup`` rules) and the
manual one-click button cannot drift from the interactive API.  Enqueued
recordings reuse the existing 30x catchup pipeline (``capture_mode="catchup"``);
idempotency comes from the (channel_id, start_time) match, so repeated hits in
the same program pull the archive exactly once.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from iptv_pilot.sources.catchup import (
    channel_catchup_hosts,
    is_allowed_catchup_url,
    normalize_timezone,
    render_catchup_url,
    url_host_key,
)

logger = logging.getLogger(__name__)

FALLBACK_PRE = timedelta(minutes=5)
FALLBACK_POST = timedelta(minutes=15)


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def resolve_catchup_channel(database, channel_id: str, start_utc: datetime, end_utc: datetime,
                            *, allow_future: bool = False, now: datetime | None = None) -> tuple[dict, str]:
    """Validate catchup window & channel config, returning ``(channel, rendered_url)``.

    Mirrors the interactive playback gate 1:1 (global switch, window sanity,
    auth health, days window, template params, host whitelist) so an accepted
    enqueue always matches what ``/api/catchup/play`` would serve.
    """
    from iptv_pilot.settings import load_catchup

    cfg = load_catchup(database)
    if not cfg.get("enabled", True):
        raise HTTPException(status_code=503, detail="全局回放功能已关闭")
    if end_utc <= start_utc:
        raise HTTPException(status_code=422, detail="结束时间必须晚于开始时间")
    if end_utc - start_utc > timedelta(hours=6):
        raise HTTPException(status_code=422, detail="单次回放时段不能超过 6 小时")
    moment = _ensure_utc(now) if now is not None else datetime.now(UTC)
    if not allow_future and start_utc > moment:
        raise HTTPException(status_code=422, detail="节目尚未开始，无法回看")
    if allow_future and start_utc > moment + timedelta(days=2):
        raise HTTPException(status_code=422, detail="回放采集开始时间过于超前")
    channel = database.channels.find_one({"channel_id": channel_id})
    if not channel:
        raise HTTPException(status_code=404, detail="频道不存在")
    catchup = channel.get("catchup")
    if not isinstance(catchup, dict) or not catchup.get("enabled"):
        raise HTTPException(status_code=422, detail="该频道未配置回放源")
    if catchup.get("health") == "auth_expired":
        raise HTTPException(status_code=409, detail="该频道回放鉴权已失效，请先在直播源页刷新回放鉴权参数")
    days = max(1, min(30, int(catchup.get("days") or 7)))
    if start_utc < moment - timedelta(days=days):
        raise HTTPException(status_code=422, detail=f"所选时段超出该频道 {days} 天回放窗口")
    try:
        rendered = render_catchup_url(
            catchup,
            start_utc,
            end_utc,
            live_url=channel.get("m3u_url"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    allowed_hosts = channel_catchup_hosts(channel)
    live_host = url_host_key(channel.get("m3u_url"))
    if live_host and catchup.get("mode") in {"append", "shift", "flussonic"} and not catchup.get("base_url"):
        allowed_hosts.add(live_host)
    if not is_allowed_catchup_url(rendered, allowed_hosts):
        raise HTTPException(status_code=403, detail="渲染后的回放主机不在该频道已登记模板白名单内")
    return channel, rendered


def enqueue_catchup_recording(database, channel_id: str, start_utc: datetime, end_utc: datetime,
                              program_title: str = "", *, now: datetime | None = None,
                              asr_enabled: bool = True, llm_enabled: bool = True,
                              push_enabled: bool = True, asr_model: str | None = None) -> dict:
    """Validate and idempotently enqueue one catchup recording (full pipeline contract).

    Returns the stored recording document plus ``deduplicated``/``retried`` flags,
    identical to the interactive endpoint. Raises the same HTTPException as
    :func:`resolve_catchup_channel` when the window or source is unusable.
    """
    from iptv_pilot.recorder import encoding as recording_encoding
    from iptv_pilot.settings import load_catchup

    start_utc = _ensure_utc(start_utc)
    end_utc = _ensure_utc(end_utc)
    moment = _ensure_utc(now) if now is not None else datetime.now(UTC)
    channel, _rendered = resolve_catchup_channel(
        database, channel_id, start_utc, end_utc, allow_future=True, now=moment
    )
    cfg = load_catchup(database)
    settle_seconds = max(0, int(cfg.get("settle_seconds", 120)))
    eligible_at = max(moment, end_utc + timedelta(seconds=settle_seconds))

    existing = database.recordings.find_one(
        {"channel_id": channel_id, "start_time": start_utc, "status": {"$ne": "cancelled"}},
        sort=[("created_at", -1)],
    )
    if existing:
        if existing.get("status") != "failed":
            return {**existing, "deduplicated": True}
        database.recordings.update_one(
            {"_id": existing["_id"]},
            {"$set": {
                "status": "queued", "capture_mode": "catchup", "end_time": end_utc,
                "scheduled_start": start_utc, "scheduled_end": end_utc, "eligible_at": eligible_at,
                "retry_count": 0, "last_error": None, "next_attempt_at": None, "claimed_by": None,
                "claim_id": None, "heartbeat_at": None, "updated_at": moment,
            }},
        )
        refreshed = database.recordings.find_one({"_id": existing["_id"]})
        return {**refreshed, "deduplicated": False, "retried": True}

    title = program_title.strip()
    if not title:
        tz = ZoneInfo(normalize_timezone((channel.get("catchup") or {}).get("timezone")))
        local_s = start_utc.astimezone(tz).strftime("%m-%d %H:%M")
        local_e = end_utc.astimezone(tz).strftime("%H:%M")
        ch_name = channel.get("name_override") or channel.get("name") or channel_id
        title = f"{ch_name} 回放 {local_s}–{local_e}"

    encode_setting = recording_encoding.load_settings(database)
    document = {
        "channel_id": channel_id,
        "program_title": title,
        "start_time": start_utc,
        "end_time": end_utc,
        "scheduled_start": start_utc,
        "scheduled_end": end_utc,
        "capture_mode": "catchup",
        "eligible_at": eligible_at,
        "status": "queued",
        "retry_count": 0,
        "asr_enabled": asr_enabled,
        "live_asr_enabled": False,
        "asr_model": asr_model,
        "llm_enabled": llm_enabled,
        "push_enabled": push_enabled,
        "auto_bookmark": False,
        "manual": True,
        "created_at": moment,
        "encode_status": "pending" if encode_setting["enabled"] else "disabled",
        "encode_retry_count": 0,
        "next_encode_attempt_at": None,
    }
    result = database.recordings.insert_one(document)
    return {**database.recordings.find_one({"_id": result.inserted_id}), "deduplicated": False}


def event_catchup_window(event) -> tuple[datetime, datetime, str]:
    """Escalation window for one watch event: bound EPG program, else [-5m, +15m]."""
    program = event.get("epg_program") or {}
    start = program.get("start_time")
    end = program.get("end_time")
    if isinstance(start, datetime) and isinstance(end, datetime) and end > start:
        return _ensure_utc(start), _ensure_utc(end), program.get("title") or ""
    first_at = _ensure_utc(event["first_at"])
    title = f"关注追录 · {event.get('term') or ''}".strip()
    return first_at - FALLBACK_PRE, first_at + FALLBACK_POST, title


def escalate_event(database, event, *, now: datetime | None = None) -> dict:
    """Idempotently schedule the full-program catchup recording for a watch event.

    Never raises for operational reasons: a channel without a usable catchup
    source marks ``catchup_state="unavailable"`` with a machine reason so the
    detail page and logs stay honest.  ``HTTPException`` carries the same
    status/detail the interactive API would return.
    """
    if event.get("catchup_recording_id"):
        recording = database.recordings.find_one({"_id": event["catchup_recording_id"]})
        if recording is not None and recording.get("status") not in {"failed", "cancelled"}:
            return {"recording_id": str(event["catchup_recording_id"]), "deduplicated": True,
                    "status": recording.get("status")}
    start, end, title = event_catchup_window(event)
    try:
        result = enqueue_catchup_recording(database, event["channel_id"], start, end, title, now=now)
    except HTTPException as exc:
        reason = str(exc.detail)[:200]
        database.watch_events.update_one({"_id": event["_id"]}, {"$set": {
            "catchup_state": "unavailable", "catchup_reason": reason,
            "catchup_checked_at": now or datetime.now(UTC),
        }})
        return {"recording_id": None, "unavailable": True, "reason": reason, "status_code": exc.status_code}
    recording_id = result["_id"]
    database.watch_events.update_one({"_id": event["_id"]}, {"$set": {
        "catchup_recording_id": recording_id, "catchup_state": "scheduled",
        "catchup_checked_at": now or datetime.now(UTC),
    }}, upsert=False)
    logger.info("watch_event_escalated event_id=%s recording_id=%s deduplicated=%s retried=%s",
                event["_id"], recording_id, bool(result.get("deduplicated")), bool(result.get("retried")))
    return {"recording_id": str(recording_id), "deduplicated": bool(result.get("deduplicated")),
            "retried": bool(result.get("retried")), "status": result.get("status")}
