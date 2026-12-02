"""Shared maintenance controls and queue-level health (not just process liveness)."""

from datetime import UTC, datetime, timedelta

from iptv_pilot.recorder.encoding import (
    encode_window_label,
    in_encode_window,
)
from iptv_pilot.recorder.encoding import (
    load_settings as load_encode_settings,
)
from iptv_pilot.settings import load_media

ACTIVE_TASKS = {
    "recorder": ("recordings", {"status": "recording"}),
    "encoder": ("recordings", {"encode_status": "encoding"}),
    "asr": ("recordings", {"status": "asr_processing"}),
    "llm": ("recordings", {"$or": [{"status": "summarizing"}, {"summary_state": "finalizing"}]}),
}


def is_draining(database, service: str) -> bool:
    return bool(database.settings.find_one({"key": f"drain:{service}", "value": True}))


def maintenance_status(database) -> dict:
    result = {name: {"draining": is_draining(database, name),
                   "active": database[collection].count_documents(query)}
            for name, (collection, query) in ACTIVE_TASKS.items()}
    result["background"] = {"draining": is_draining(database, "background"),
                            "active": database.runtime_jobs.count_documents({"active": True})}
    result["asr"]["active"] += database.live_chunks.count_documents({"state": "processing", "lease_until": {"$gt": datetime.now(UTC)}})
    result["llm"]["active"] += database.recordings.count_documents({"live_summary_lease": {"$gt": datetime.now(UTC)}})
    for name in ("web", "push", "scheduler", "epg-engine", "stream-quality", "channel-sync"):
        result.setdefault(name, {"draining": is_draining(database, name),
                                 "active": database.runtime_jobs.count_documents({"_id": name, "active": True})})
    return result


def pipeline_status(database, now=None) -> dict:
    now = now or datetime.now(UTC)
    media = load_media(database)
    wait_limit = timedelta(seconds=max(60, int(media["queue_wait_warning_seconds"])))
    progress_limit = timedelta(seconds=max(60, int(media["queue_progress_warning_seconds"])))
    specs = {
        "asr": ({"status": "completed", "asr_enabled": {"$ne": False}},
                {"status": "asr_processing"}, {"status": "asr_failed"},
                "asr_progress_at", "asr_started_at", "asr_completed_at", "next_asr_attempt_at"),
        "encoder": ({"encode_status": "pending", "status": {"$in": ["completed", "asr_processing", "asr_done", "summarizing", "summarized", "asr_failed", "summary_failed"]}},
            {"encode_status": "encoding"}, {"encode_status": "failed"},
            "encode_progress_at", "encode_started_at", "encoded_at", "next_encode_attempt_at"),
        "llm": ({"llm_enabled": {"$ne": False}, "$or": [
                    {"status": "asr_done", "summary_state": {"$nin": ["done", "finalizing", "failed"]}},
                    {"status": "recording", "asr_state": "done", "summary_state": {"$nin": ["done", "finalizing", "failed"]}}]},
                {"$or": [{"status": "summarizing"}, {"summary_state": "finalizing"}]},
                {"$or": [{"status": "summary_failed"}, {"summary_state": "failed"}]},
                "summary_started_at", "summary_started_at", "summary_completed_at", "next_summary_attempt_at"),
    }
    result = {}
    for name, (waiting, active, failed, progress, started, completed, retry) in specs.items():
        pending = list(database.recordings.find(waiting, {"completed_at": 1, retry: 1}))
        ready = [row for row in pending if row.get(retry) is None or
                 (isinstance(row[retry], datetime) and row[retry] <= now)]
        ready_times = [max(row.get("completed_at") or now,
                           row.get(retry) or row.get("completed_at") or now) for row in ready]
        oldest_ready = min(ready_times, default=None)
        oldest_at = min((row.get("completed_at") or now for row in pending), default=None)
        running = list(database.recordings.find(active, {progress: 1, started: 1}))
        stalled_active = any(now - (r.get(progress) or r.get(started) or now) > progress_limit
                             for r in running)
        stalled_waiting = bool(oldest_ready and now-oldest_ready > wait_limit and not running)
        latest = database.recordings.find_one({completed: {"$type": "date"}},
                                              sort=[(completed, -1)]) or {}
        result[name] = {"pending": len(pending), "retrying": len(pending)-len(ready),
                        "active": len(running), "failed": database.recordings.count_documents(failed),
                        "oldest_pending_at": oldest_at, "oldest_ready_at": oldest_ready,
                        "last_success_at": latest.get(completed),
                        "stalled": (stalled_active or stalled_waiting) and not is_draining(database, name),
                        "draining": is_draining(database, name)}
    ready = result["encoder"]["pending"]
    result["encoder"]["blocked"] = max(0, database.recordings.count_documents({"encode_status": "pending"})-ready)
    enc_settings = load_encode_settings(database)
    if not enc_settings.get("enabled"):
        result["encoder"]["disabled"] = True
        result["encoder"]["window_deferred"] = False
        if result["encoder"]["active"] == 0:
            result["encoder"]["stalled"] = False
    elif not in_encode_window(enc_settings, now):
        result["encoder"]["window_deferred"] = True
        result["encoder"]["window_label"] = encode_window_label(enc_settings)
        # Waiting outside the scheduled encode window is intentional; only alert
        # if an already-running encode job stops making progress.
        running_enc = list(database.recordings.find(specs["encoder"][1], {"encode_progress_at": 1, "encode_started_at": 1}))
        stalled_active_enc = any(
            now - (r.get("encode_progress_at") or r.get("encode_started_at") or now) > progress_limit
            for r in running_enc
        )
        result["encoder"]["stalled"] = stalled_active_enc and not is_draining(database, "encoder")
    else:
        result["encoder"]["window_deferred"] = False
        if enc_settings.get("schedule_enabled"):
            result["encoder"]["window_label"] = encode_window_label(enc_settings)
    live_waiting = database.live_chunks.count_documents({"state": "ready"})
    live_active = database.live_chunks.count_documents({"state": "processing"})
    samples = list(database.live_chunks.find({"state": "done"}, {"created_at": 1, "done_at": 1}).sort("done_at", -1).limit(100))
    latencies = sorted((r["done_at"]-r["created_at"]).total_seconds() for r in samples if r.get("done_at") and r.get("created_at"))
    oldest = database.live_chunks.find_one({"state": "ready"}, sort=[("created_at", 1)]) or {}
    result["live_asr"] = {"pending": live_waiting, "active": live_active,
                           "failed": database.live_chunks.count_documents({"state": "failed"}),
                           "draining": is_draining(database, "asr"),
                           "stalled": bool(oldest.get("created_at") and now-oldest["created_at"] > timedelta(seconds=90)) and not is_draining(database, "asr"),
                           "last_success_at": samples[0].get("done_at") if samples else None,
                           "p95_processing_lag_seconds": latencies[min(len(latencies)-1, int(len(latencies)*.95))] if latencies else None}
    return result
