"""Daily media lifecycle patrol: reclaim large video files, keep knowledge forever.

This is the *safe* automatic slimming mechanism described in ADR-0007.  It only
unlinks the big ``.mp4``/``.ts`` video artifacts of finished, non-bookmarked
recordings and marks them ``media_state="purged"``.  It NEVER deletes the
``recordings`` row, ``transcripts``, ``summaries``, ``screen_text_tracks`` or any
Qdrant vector — the private knowledge index keeps purged recordings searchable
and the web player seamlessly falls back to 7-day online catchup playback.

Manual "delete recording" (which removes the row) keeps its existing full
cascade cleanup; this patrol is a different, knowledge-preserving contract.

The patrol runs inside a service that already holds ``/data/recordings:rw``
(the encoder), so no read-only container gains write access.
"""

from __future__ import annotations

import logging
import os
import shutil
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

from iptv_pilot.common.media_refs import retire_files
from iptv_pilot.settings import load_media_lifecycle, store

logger = logging.getLogger(__name__)

GIB = 1024 ** 3
STATE_KEY = "media_lifecycle_state"

# Statuses where recording + ASR + LLM have all reached a terminal state and the
# local video is no longer required by any pipeline stage.
TERMINAL_STATUSES = {"summarized", "asr_failed", "summary_failed", "failed", "cancelled"}
IN_FLIGHT_ENCODE = {"pending", "encoding"}
IN_FLIGHT_OCR = {"pending", "processing", "retryable"}
DONE_ASR = {"done", "failed", "skipped", "disabled"}


def recordings_root() -> Path:
    return Path(os.getenv("RECORDINGS_ROOT", "/data/recordings")).resolve()


def free_bytes(root: Path | None = None) -> int:
    try:
        return shutil.disk_usage(str(root or recordings_root())).free
    except OSError:
        return 0


def load_state(database) -> dict:
    return store.load_document(database, STATE_KEY)


def _save_state(database, state: dict) -> None:
    store.save_document(database, STATE_KEY, state)


def _bookmark_exempt_ids(database) -> set:
    """Recording ids protected by a recording bookmark or a summary bookmark."""
    exempt: set = set()
    bookmarks = getattr(database, "bookmarks", None)
    if bookmarks is None:
        return exempt
    summary_ids = []
    for row in bookmarks.find({}, {"item_type": 1, "item_id": 1}):
        if row.get("item_type") == "recording" and row.get("item_id") is not None:
            exempt.add(row["item_id"])
        elif row.get("item_type") == "summary" and row.get("item_id") is not None:
            summary_ids.append(row["item_id"])
    if summary_ids:
        for row in database.summaries.find({"_id": {"$in": summary_ids}}, {"recording_id": 1}):
            if row.get("recording_id") is not None:
                exempt.add(row["recording_id"])
    return exempt


def _in_flight(recording: dict, now: datetime) -> bool:
    if recording.get("status") not in TERMINAL_STATUSES:
        return True
    if recording.get("encode_status") in IN_FLIGHT_ENCODE:
        return True
    if recording.get("ocr_state") in IN_FLIGHT_OCR:
        return True
    aux_until = recording.get("aux_pending_until")
    if isinstance(aux_until, datetime) and aux_until > now:
        return True
    if recording.get("asr_enabled", True) and recording.get("asr_state") not in DONE_ASR:
        return True
    return False


def _media_paths(recording: dict) -> list[str]:
    paths = []
    for key in ("file_path", "asr_source_path", "original_file_path"):
        value = recording.get(key)
        if value:
            paths.append(value)
    for part in recording.get("recording_parts") or []:
        for key in ("path", "original_path"):
            value = part.get(key)
            if value:
                paths.append(value)
    # de-duplicate while preserving order
    return list(dict.fromkeys(paths))


def _age(recording: dict) -> datetime | None:
    for key in ("completed_at", "start_time", "created_at"):
        value = recording.get(key)
        if isinstance(value, datetime):
            return value if value.tzinfo else value.replace(tzinfo=UTC)
    return None


def purge_once(database, *, settings: dict | None = None, now: datetime | None = None) -> dict:
    """Run one knowledge-preserving purge pass. Returns a stats dict.

    No-op (``ran=False``) when disabled or when neither the retention window nor
    the low-disk watermark is active.  Every candidate must clear the triple
    exemption: bookmark, in-flight processing, and cross-process reader lease.
    """
    cfg = settings if settings is not None else load_media_lifecycle(database)
    moment = now or datetime.now(UTC)
    stats = {"ran": False, "purged": 0, "freed_bytes": 0, "trigger": None, "skipped": 0}
    if not cfg.get("enabled"):
        return stats

    retention_days = int(cfg.get("retention_days") or 0)
    min_free = float(cfg.get("min_free_gib") or 0.0) * GIB
    batch_limit = max(1, int(cfg.get("batch_limit") or 20))
    root = recordings_root()
    cutoff = moment - timedelta(days=retention_days) if retention_days > 0 else None
    free = free_bytes(root)
    low_disk = min_free > 0 and free < min_free
    if cutoff is None and not low_disk:
        return stats

    exempt = _bookmark_exempt_ids(database)
    query = {"status": {"$in": sorted(TERMINAL_STATUSES)}, "media_state": {"$ne": "purged"}}
    candidates = list(database.recordings.find(query).sort("start_time", 1))
    purged = 0
    freed = 0
    skipped = 0
    trigger = None
    for recording in candidates:
        if purged >= batch_limit:
            break
        rid = recording["_id"]
        if rid in exempt:
            skipped += 1
            continue
        if _in_flight(recording, moment):
            skipped += 1
            continue
        age = _age(recording)
        by_retention = cutoff is not None and age is not None and age < cutoff
        by_low_disk = low_disk and free < min_free
        if not (by_retention or by_low_disk):
            continue
        paths = _media_paths(recording)
        existing = [Path(p) for p in paths if Path(p).is_file()]
        if not existing:
            # Nothing on disk to reclaim; mark purged so we stop reconsidering it.
            database.recordings.update_one(
                {"_id": rid, "media_state": {"$ne": "purged"}},
                {"$set": {"media_state": "purged", "media_purged_at": moment,
                          "purged_bytes": 0, "encode_status": "purged"}},
            )
            purged += 1
            trigger = trigger or ("retention" if by_retention else "low_disk")
            continue
        size = sum(p.stat().st_size for p in existing)
        # retire_files reserves every artifact against cross-process MediaReader
        # leases before unlinking; a busy reader makes it return False (skip).
        if not retire_files(database, [str(p) for p in existing], root=root):
            skipped += 1
            continue
        database.recordings.update_one(
            {"_id": rid, "media_state": {"$ne": "purged"}},
            {"$set": {"media_state": "purged", "media_purged_at": moment,
                      "purged_bytes": size, "encode_status": "purged"}},
        )
        purged += 1
        freed += size
        free = free_bytes(root)
        trigger = trigger or ("retention" if by_retention else "low_disk")
        logger.info(
            "media_lifecycle_purged recording_id=%s trigger=%s freed_bytes=%s",
            rid, "retention" if by_retention else "low_disk", size,
        )

    stats.update(ran=True, purged=purged, freed_bytes=freed, trigger=trigger, skipped=skipped)
    if purged or skipped:
        state = load_state(database)
        state.update({
            "last_run_at": moment,
            "last_purged": purged,
            "last_freed_bytes": freed,
            "last_trigger": trigger,
            "total_purged": int(state.get("total_purged") or 0) + purged,
            "total_freed_bytes": int(state.get("total_freed_bytes") or 0) + freed,
        })
        _save_state(database, state)
    return stats


def media_lifecycle_loop(database, stop: threading.Event) -> None:
    """Daily patrol thread; interval and enablement are read from managed settings."""
    while not stop.is_set():
        interval = 86400
        try:
            cfg = load_media_lifecycle(database)
            interval = max(60, int(cfg.get("interval_seconds") or 86400))
            if cfg.get("enabled"):
                purge_once(database, settings=cfg)
        except Exception:
            logger.exception("media lifecycle patrol failed")
        stop.wait(interval)


def status_block(database) -> dict:
    """Public monitoring summary for /api/system/status."""
    cfg = load_media_lifecycle(database)
    state = load_state(database)
    root = recordings_root()
    usage = None
    try:
        usage = shutil.disk_usage(str(root))
    except OSError:
        usage = None
    return {
        "enabled": bool(cfg.get("enabled")),
        "interval_seconds": int(cfg.get("interval_seconds") or 86400),
        "retention_days": int(cfg.get("retention_days") or 0),
        "min_free_gib": float(cfg.get("min_free_gib") or 0.0),
        "batch_limit": int(cfg.get("batch_limit") or 20),
        "last_run_at": state.get("last_run_at"),
        "last_purged": state.get("last_purged", 0),
        "last_freed_bytes": state.get("last_freed_bytes", 0),
        "total_purged": state.get("total_purged", 0),
        "total_freed_bytes": state.get("total_freed_bytes", 0),
        "purged_recordings": database.recordings.count_documents({"media_state": "purged"}),
        "free_bytes": usage.free if usage else None,
        "total_bytes": usage.total if usage else None,
    }
