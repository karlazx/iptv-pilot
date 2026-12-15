"""Daily media lifecycle patrol: reclaim large video files, keep knowledge forever.

This is the *safe* automatic slimming mechanism.  It only unlinks the big
``.mp4``/``.ts`` video artifacts of finished, non-bookmarked recordings and marks
them ``media_state="purged"``.  It NEVER deletes the ``recordings`` row,
``transcripts``, ``summaries``, ``screen_text_tracks`` or any vector index — the
knowledge index keeps purged recordings searchable and the web player seamlessly
falls back to online catchup playback while the program is still in window.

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
from iptv_pilot.common.runtime import is_draining
from iptv_pilot.settings import load_media_lifecycle, store

logger = logging.getLogger(__name__)

GIB = 1024 ** 3
STATE_KEY = "media_lifecycle_state"

# Statuses where the recording pipeline has reached a terminal state.  The two
# extra statuses (completed / asr_done) are only finished when the downstream
# stages are disabled — see ``_pipeline_finished``.
CANDIDATE_STATUSES = {
    "summarized", "asr_failed", "summary_failed", "failed", "cancelled",
    "asr_done", "completed",
}
IN_FLIGHT_ENCODE = {"pending", "encoding"}
# Explicit OCR activity.  ``ocr_state is None`` is NOT treated as in-flight here:
# the core must also work without any OCR extension.  A pending OCR pass is
# instead protected by ``aux_pending_until`` (set by the OCR scheduler before it
# claims a recording) and by the cross-process MediaReader lease during decode.
IN_FLIGHT_OCR = {"pending", "processing", "retryable"}

# Only the fields the patrol needs; avoids pulling large parts/error blobs into
# memory and bounds the per-pass scan.
_PROJECTION = {
    "status": 1, "asr_enabled": 1, "asr_state": 1, "llm_enabled": 1, "summary_state": 1,
    "encode_status": 1, "ocr_state": 1, "aux_pending_until": 1, "analysis_edit_lease": 1,
    "keep_original": 1, "media_state": 1, "start_time": 1, "completed_at": 1, "created_at": 1,
    "file_path": 1, "asr_source_path": 1, "original_file_path": 1,
    "recording_parts.path": 1, "recording_parts.original_path": 1,
}


def recordings_root() -> Path:
    return Path(os.getenv("RECORDINGS_ROOT", "/data/recordings")).resolve()


def free_bytes(root: Path | None = None) -> int | None:
    """Free bytes on the recordings volume, or ``None`` when it cannot be read.

    Returning ``None`` (not 0) on failure is critical: a transient mount hiccup
    must never be mistaken for a full disk and trigger mass reclamation.
    """
    try:
        return shutil.disk_usage(str(root or recordings_root())).free
    except OSError:
        return None


def ensure_indexes(database) -> None:
    try:
        database.recordings.create_index("media_state")
    except Exception:
        logger.warning("media_lifecycle index creation deferred", exc_info=True)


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


def _pipeline_finished(recording: dict) -> bool:
    status = recording.get("status")
    if status in {"summarized", "asr_failed", "summary_failed", "failed", "cancelled"}:
        return True
    # ASR done but LLM disabled -> nothing downstream needs the media.
    if status == "asr_done" and recording.get("llm_enabled", True) is False:
        return True
    # Recording done with both ASR and LLM disabled (pure capture subscription).
    if (status == "completed" and recording.get("asr_enabled", True) is False
            and recording.get("llm_enabled", True) is False):
        return True
    return False


def _in_flight(recording: dict, now: datetime) -> bool:
    # ``_pipeline_finished`` already encodes the disabled-stage logic, so a
    # terminal status here means no ASR/LLM stage will ever need the media again.
    if not _pipeline_finished(recording):
        return True
    if recording.get("encode_status") in IN_FLIGHT_ENCODE:
        return True
    if recording.get("ocr_state") in IN_FLIGHT_OCR:
        return True
    aux_until = recording.get("aux_pending_until")
    if isinstance(aux_until, datetime) and aux_until > now:
        return True
    edit_lease = recording.get("analysis_edit_lease")
    if isinstance(edit_lease, datetime) and edit_lease > now:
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
    return list(dict.fromkeys(paths))


def _age(recording: dict) -> datetime | None:
    for key in ("completed_at", "start_time", "created_at"):
        value = recording.get(key)
        if isinstance(value, datetime):
            return value if value.tzinfo else value.replace(tzinfo=UTC)
    return None


def purge_once(database, *, settings: dict | None = None, now: datetime | None = None) -> dict:
    """Run one knowledge-preserving purge pass. Returns a stats dict.

    No-op (``ran=False``) when disabled, draining, or when neither the retention
    window nor the low-disk watermark is active.  Every candidate must clear the
    exemptions: bookmark, in-flight processing, keep-original, and the
    cross-process reader lease.  A single bad row never aborts the whole pass.
    """
    cfg = settings if settings is not None else load_media_lifecycle(database)
    moment = now or datetime.now(UTC)
    stats = {"ran": False, "purged": 0, "freed_bytes": 0, "trigger": None,
             "skipped": 0, "below_watermark": False}
    if not cfg.get("enabled") or is_draining(database, "encoder"):
        return stats

    retention_days = int(cfg.get("retention_days") or 0)
    min_free = float(cfg.get("min_free_gib") or 0.0) * GIB
    batch_limit = max(1, int(cfg.get("batch_limit") or 20))
    root = recordings_root()
    cutoff = moment - timedelta(days=retention_days) if retention_days > 0 else None
    free = free_bytes(root)
    # Unknown free space (mount hiccup) must not trigger low-disk reclamation.
    low_disk = min_free > 0 and free is not None and free < min_free
    if cutoff is None and not low_disk:
        return stats
    if not root.is_dir():
        logger.warning("media_lifecycle skipped: recordings root unavailable root=%s", root)
        return stats

    exempt = _bookmark_exempt_ids(database)
    query = {
        "status": {"$in": sorted(CANDIDATE_STATUSES)},
        "media_state": {"$ne": "purged"},
        "keep_original": {"$ne": True},
    }
    # Bound the scan: oldest first, only the fields we need.  The existing
    # start_time index serves the ascending scan; projection avoids loading
    # large blobs and the limit caps per-pass memory.
    candidates = list(
        database.recordings.find(query, _PROJECTION)
        .sort("start_time", 1).limit(batch_limit * 20)
    )
    purged = 0
    freed = 0
    skipped = 0
    trigger = None
    try:
        for recording in candidates:
            if purged >= batch_limit:
                break
            rid = recording["_id"]
            if rid in exempt or _in_flight(recording, moment):
                skipped += 1
                continue
            age = _age(recording)
            by_retention = cutoff is not None and age is not None and age < cutoff
            by_low_disk = low_disk and free is not None and free < min_free
            if not (by_retention or by_low_disk):
                continue
            try:
                paths = [Path(p) for p in _media_paths(recording)]
                # Never touch artifacts outside the recordings root.
                paths = [p for p in paths if p.is_relative_to(root) and p != root]
                existing = [p for p in paths if p.is_file()]
                if not existing:
                    # Only mark purged when the volume is readable and the file
                    # is genuinely gone — not when a mount glitch hides it.
                    if free is None:
                        skipped += 1
                        continue
                    database.recordings.update_one(
                        {"_id": rid, "media_state": {"$ne": "purged"}},
                        {"$set": {"media_state": "purged", "media_purged_at": moment,
                                  "purged_bytes": 0, "encode_status": "purged"}},
                    )
                    purged += 1
                    trigger = trigger or ("retention" if by_retention else "low_disk")
                    continue
                size = sum(p.stat().st_size for p in existing)
                if not retire_files(database, [str(p) for p in existing], root=root):
                    skipped += 1
                    continue
                database.recordings.update_one(
                    {"_id": rid, "media_state": {"$ne": "purged"}},
                    {"$set": {"media_state": "purged", "media_purged_at": moment,
                              "purged_bytes": size, "encode_status": "purged"}},
                )
            except (ValueError, OSError):
                # A dirty path or a concurrent unlink must not abort the pass.
                skipped += 1
                logger.warning("media_lifecycle candidate skipped recording_id=%s", rid, exc_info=True)
                continue
            purged += 1
            freed += size
            free = free_bytes(root)
            trigger = trigger or ("retention" if by_retention else "low_disk")
            logger.info(
                "media_lifecycle_purged recording_id=%s trigger=%s freed_bytes=%s",
                rid, "retention" if by_retention else "low_disk", size,
            )
    finally:
        stats.update(ran=True, purged=purged, freed_bytes=freed, trigger=trigger, skipped=skipped)
        stats["below_watermark"] = bool(low_disk and free is not None and free < min_free)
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
    """Daily patrol thread; interval and enablement are read from managed settings.

    When a low-disk pass ends still below the watermark, catch up at a short
    interval instead of waiting a full day, so the volume cannot fill up between
    daily passes.
    """
    ensure_indexes(database)
    while not stop.is_set():
        interval = 86400
        below = False
        try:
            cfg = load_media_lifecycle(database)
            interval = max(60, int(cfg.get("interval_seconds") or 86400))
            if cfg.get("enabled"):
                below = purge_once(database, settings=cfg).get("below_watermark", False)
        except Exception:
            logger.exception("media lifecycle patrol failed")
        stop.wait(60 if below else interval)


def status_block(database) -> dict:
    """Public monitoring summary for /api/system/status."""
    cfg = load_media_lifecycle(database)
    state = load_state(database)
    root = recordings_root()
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
