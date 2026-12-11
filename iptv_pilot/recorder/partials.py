"""Preserve sealed attempts without stitching sources with different delays."""

import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from iptv_pilot.settings import load_recording_runtime

EARLY_EXIT_COOLDOWN_MINUTES = 120
EARLY_EXIT_MAX_COOLDOWN_MINUTES = 1440
EARLY_EXIT_WINDOW = 5
EARLY_EXIT_THRESHOLD = 2


def _cooldown_minutes(base_minutes: int, streak: int) -> int:
    """Stepped backoff: base (e.g. 2h) -> 3x (6h) -> 12x (24h), capped at 24h."""
    if streak <= EARLY_EXIT_THRESHOLD:
        multiplier = 1
    elif streak == EARLY_EXIT_THRESHOLD + 1:
        multiplier = 3
    else:
        multiplier = 12
    return min(EARLY_EXIT_MAX_COOLDOWN_MINUTES, max(5, base_minutes) * multiplier)


def report_source(database, recording, success, duration=0, *, attempt_key=None):
    source_id = recording.get("source_id")
    if not source_id:
        return
    now = datetime.now(UTC)
    runtime = load_recording_runtime(database)
    base_cooldown = int(runtime["source_early_exit_cooldown_minutes"])
    clear_min_seconds = int(runtime["source_cooldown_clear_min_seconds"])
    identity = f"{recording['_id']}:{recording.get('claim_id')}:{source_id}:{int(bool(success))}"
    if attempt_key:
        identity = f"{identity}:{attempt_key}"
    result = database.source_recording_events.update_one({"_id": identity}, {"$setOnInsert": {
        "source_id": source_id, "success": success, "duration": duration, "created_at": now}}, upsert=True)
    if not result.upserted_id:
        return
    events = list(database.source_recording_events.find({"source_id": source_id}).sort("created_at", -1).limit(20))
    failures = sum(not e["success"] for e in events)
    recent = events[:EARLY_EXIT_WINDOW]
    recent_failures = sum(not e["success"] for e in recent)
    streak = 0
    for event in events:
        if not event.get("success"):
            streak += 1
        else:
            break
    update = {"recording_health": {"attempts": len(events), "failures": failures,
                                   "score": round(100*(len(events)-failures)/len(events)),
                                   "last_observed_at": now}}
    if not success:
        update.update(last_fail_at=now, last_error="recording stream interrupted or incomplete",
                      early_exit_streak=streak)
        if recent_failures >= EARLY_EXIT_THRESHOLD:
            cooldown_minutes = _cooldown_minutes(base_cooldown, streak)
            update["early_exit_cooldown_until"] = now + timedelta(minutes=cooldown_minutes)
    elif float(duration or 0) >= clear_min_seconds:
        update["early_exit_cooldown_until"] = None
        update["early_exit_streak"] = 0
    database.sources.update_one({"source_id": source_id}, {"$set": update,
        "$inc": {"recording_failures_total": int(not success)}})


def part_metadata(recording, path, started, duration, method):
    origin = recording.get("timeline_origin") or recording.get("capture_started_at") or started
    return {"id": uuid.uuid4().hex, "path": str(path), "started_at": started,
            "ended_at": datetime.now(UTC), "offset": max(0, (started-origin).total_seconds()),
            "duration": duration, "size_bytes": Path(path).stat().st_size,
            "source_id": recording.get("source_id"), "epoch": recording.get("claim_id"),
            "method": method, "sealed": True}


def save_partial(database, recording, path, started, method="interrupted"):
    from iptv_pilot.recorder.main import probe_media_duration

    path = Path(path)
    runtime = load_recording_runtime(database)
    if not path.resolve().is_relative_to(Path(os.getenv("RECORDINGS_ROOT", "/data/recordings")).resolve()):
        raise ValueError("partial recording is outside recordings root")
    if not path.is_file() or path.stat().st_size < int(runtime["partial_min_bytes"]):
        return None
    saved = path.with_name(path.stem+".saved-"+uuid.uuid4().hex[:12]+".ts")
    if method == "worker_lost":
        # The old process may still be alive during a heartbeat partition.
        # Copy a bounded prefix instead of renaming a file it can keep growing.
        remaining = path.stat().st_size
        with path.open("rb") as source, saved.open("wb") as output:
            while remaining:
                data = source.read(min(1048576, remaining))
                if not data:
                    break
                output.write(data)
                remaining -= len(data)
        duration = probe_media_duration(saved)
        if duration is None or duration < float(runtime["partial_min_seconds"]):
            saved.unlink(missing_ok=True)
            return None
    else:
        duration = probe_media_duration(path)
        if duration is None or duration < float(runtime["partial_min_seconds"]):
            return None
        path.replace(saved)
    part = part_metadata(recording, saved, started, duration, method)
    result = database.recordings.update_one({"_id": recording["_id"], "claim_id": recording.get("claim_id"),
        "recording_parts": {"$not": {"$elemMatch": {"epoch": recording.get("claim_id"), "method": method}}}},
        {"$push": {"recording_parts": part}, "$set": {"partial": True, "has_saved_parts": True,
            "timeline_origin": recording.get("timeline_origin") or started,
            "live_state": "fallback", "asr_state": "waiting", "summary_state": "waiting"}})
    if result.matched_count:
        recording.setdefault("recording_parts", []).append(part)
        recording["partial"] = True
        return part
    if database.recordings.find_one({"_id": recording["_id"], "recording_parts": {"$elemMatch": {
            "epoch": recording.get("claim_id"), "method": method}}}):
        saved.unlink(missing_ok=True)
    return None


def coverage_metrics(recording) -> dict:
    """Summarize total coverage ratio and missing seconds for list/detail views."""
    cov = coverage(recording)
    start = recording.get("start_time")
    end = recording.get("end_time")
    expected = (end - start).total_seconds() if start and end else cov["timeline_seconds"]
    expected = max(1.0, float(expected or 0))
    covered = float(cov["covered_seconds"] or 0)
    missing = round(sum(max(0.0, float(g["end"]) - float(g["start"])) for g in cov["missing_intervals"]), 1)
    return {
        "parts_count": len(recording.get("recording_parts") or []),
        "coverage_ratio": min(1.0, round(covered / expected, 4)),
        "missing_seconds": missing,
    }


def publish_partial(database, recording, reason):
    row = database.recordings.find_one({"_id": recording["_id"], "claim_id": recording.get("claim_id")})
    if not row or not row.get("recording_parts"):
        return False
    parts = row["recording_parts"]
    readable = [p for p in parts if Path(p["path"]).is_file()]
    if not readable:
        return False
    latest = readable[-1]
    metrics = coverage_metrics(row)
    database.recordings.update_one({"_id": recording["_id"], "claim_id": recording.get("claim_id")}, {"$set": {
        "status": "completed", "capture_state": "partial", "capture_error": str(reason)[:500],
        "partial": True, "has_saved_parts": True, "file_path": latest["path"],
        "asr_source_path": latest["path"], "duration_sec": round(sum(p["duration"] for p in readable)),
        "size_bytes": sum(p["size_bytes"] for p in readable),
        "parts_count": metrics["parts_count"], "coverage_ratio": metrics["coverage_ratio"],
        "missing_seconds": metrics["missing_seconds"],
        "live_state": "fallback", "asr_state": "waiting",
        "summary_state": "waiting", "completed_at": datetime.now(UTC), "next_asr_attempt_at": None,
        "encode_status": "pending", "next_encode_attempt_at": None}})
    return True


def coverage(recording):
    parts = sorted(recording.get("recording_parts", []), key=lambda p: p["offset"])
    origin = recording.get("timeline_origin") or recording.get("capture_started_at")
    missing, cursor, covered = [], 0.0, 0.0
    lower = max(0, (recording.get("start_time", origin)-origin).total_seconds()) if origin else 0
    upper = max(lower, (recording.get("end_time", origin)-origin).total_seconds()) if origin else 0
    cursor = lower
    for part in parts:
        first, last = max(lower, part["offset"]), min(upper, part["offset"]+part["duration"])
        if last <= first:
            continue
        if first > cursor+.5:
            missing.append({"start": cursor, "end": first})
        covered += max(0, last-max(cursor, first))
        cursor = max(cursor, last)
    if upper > cursor+.5:
        missing.append({"start": cursor, "end": upper})
    return {"incomplete": bool(recording.get("partial")), "missing_intervals": missing,
            "covered_seconds": round(covered, 2), "timeline_seconds": upper,
            "parts": [
                {
                    **{k: v for k, v in p.items() if k != "path"},
                    "hls_vod": Path(p.get("path") or "").suffix.lower() in {".ts", ".m2ts", ".mts"},
                }
                for p in parts
            ]}
