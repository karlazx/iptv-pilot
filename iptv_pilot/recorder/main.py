from __future__ import annotations

import logging
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from iptv_pilot.common.db import configure_logging, connect_database
from iptv_pilot.common.ffmpeg import ffmpeg_environment
from iptv_pilot.recorder.encoding import load_settings as load_encode_settings
from iptv_pilot.settings import load_live_analysis, load_recording_runtime
from iptv_pilot.watch import enabled as watch_enabled

logger = logging.getLogger(__name__)
RECORDING_ROOT = Path("/data/recordings")
WORKER_ID = f"{socket.gethostname()}:{os.getpid()}"
IN_PLACE_RETRY_DELAY = 3
IN_PLACE_SWITCH_DELAY = 2
_CAPTURE_POLL_SECONDS = 1.0
_CAPTURE_LOCAL = threading.local()


class StreamStalledError(RuntimeError):
    """Raised when ffmpeg stops writing bytes for longer than the stall timeout."""


def safe_name(value: str) -> str:
    cleaned = re.sub(r"[^\w\-.一-鿿]+", "_", value, flags=re.UNICODE).strip("._")
    return cleaned[:100] or "untitled"


def recording_concurrency(database=None) -> int:
    return int(load_recording_runtime(database)["concurrency"])


def max_per_channel(concurrency: int | None = None, database=None) -> int:
    limit = int(load_recording_runtime(database)["max_per_channel"])
    ceiling = concurrency or recording_concurrency(database)
    return max(1, min(ceiling, limit))


def late_grace_seconds(database=None) -> int:
    return int(load_recording_runtime(database)["late_grace_seconds"])


def lease_seconds(database=None) -> int:
    return int(load_recording_runtime(database)["lease_seconds"])


def heartbeat_seconds(database=None) -> int:
    runtime = load_recording_runtime(database)
    return min(int(runtime["heartbeat_seconds"]), int(runtime["lease_seconds"]))


def lease_ttl_seconds(database=None) -> int:
    """How long a channel slot stays reserved without a heartbeat."""
    return max(120, heartbeat_seconds(database) * 4)


def min_window_seconds(database=None) -> int:
    return int(load_recording_runtime(database)["min_window_seconds"])


def retry_min_fraction(database=None) -> float:
    """Minimum share of the original window a retry must still cover.

    A retry that starts after most of the programme has aired records only the
    tail, fails the duration check, and burns another attempt. Require a
    meaningful share of the content to still be ahead of us.
    """
    return float(load_recording_runtime(database)["retry_min_fraction"])


def retry_delay_seconds(error: str, database=None) -> int:
    """Back off longer when the upstream is rejecting us outright.

    A transport-level failure (5xx, connection refused, DNS) needs time to
    recover, while a short capture may simply be a single dropped segment.
    """
    runtime = load_recording_runtime(database)
    normalized = (error or "").lower()
    if any(token in normalized for token in ("502", "503", "504", "bad gateway",
                                             "connection refused", "server error")):
        return int(runtime["retry_upstream_delay_seconds"])
    return int(runtime["retry_delay_seconds"])


def remaining_window(recording: dict, now: datetime | None = None) -> float:
    end = recording.get("scheduled_end") or recording.get("end_time")
    if not end:
        return 0.0
    return (end - (now or datetime.now(UTC))).total_seconds()


class RecordingHeartbeat:
    """Refresh ``heartbeat_at`` so long recordings are never reclaimed."""

    def __init__(self, database) -> None:
        self.database = database
        self._lock = threading.Lock()
        self._active: dict[str, tuple[object, str, datetime]] = {}
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="recording-heartbeat", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def register(self, claim_id: str, recording_id, channel_id: str) -> None:
        with self._lock:
            self._active[claim_id] = (recording_id, channel_id, datetime.now(UTC))

    def unregister(self, claim_id: str) -> None:
        with self._lock:
            self._active.pop(claim_id, None)

    def _run(self) -> None:
        interval = heartbeat_seconds(self.database)
        ttl = lease_ttl_seconds(self.database)
        while not self._stop.wait(interval):
            with self._lock:
                active = list(self._active.items())
            if not active:
                continue
            now = datetime.now(UTC)
            for claim_id, (recording_id, channel_id, _) in active:
                try:
                    result = self.database.recordings.update_one(
                        {"_id": recording_id, "claim_id": claim_id},
                        {"$set": {"heartbeat_at": now}},
                    )
                    if not result.matched_count:
                        logger.warning("heartbeat lost claim id=%s claim=%s", recording_id, claim_id)
                        continue
                    self.database.recorder_leases.update_one(
                        {"_id": channel_id},
                        {"$set": {"claims.$[c].expires_at": now + timedelta(seconds=ttl)}},
                        array_filters=[{"c.claim_id": claim_id}],
                    )
                except Exception:
                    logger.warning("heartbeat update failed claim=%s", claim_id, exc_info=True)


def _claim_id() -> str:
    return uuid.uuid4().hex


def acquire_channel_slot(database, recording: dict, claim_id: str) -> bool:
    """Atomically reserve one of the per-channel capture slots."""
    channel_id = recording["channel_id"]
    now = datetime.now(UTC)
    expires = now + timedelta(seconds=lease_ttl_seconds(database))
    database.recorder_leases.update_one(
        {"_id": channel_id},
        {"$pull": {"claims": {"expires_at": {"$lt": now}}}},
    )
    limit = max_per_channel(database=database)
    claim = {"claim_id": claim_id, "expires_at": expires}
    condition = {
        "_id": channel_id,
        "$expr": {
            "$lt": [
                {
                    "$size": {
                        "$filter": {
                            "input": {"$ifNull": ["$claims", []]},
                            "as": "slot",
                            "cond": {"$gt": ["$$slot.expires_at", now]},
                        }
                    }
                },
                limit,
            ]
        },
    }
    update = {
        "$push": {"claims": claim},
        "$set": {"updated_at": now},
    }
    if database.recorder_leases.find_one_and_update(
        condition, update, return_document=ReturnDocument.AFTER
    ) is not None:
        return True
    try:
        database.recorder_leases.insert_one(
            {"_id": channel_id, "claims": [claim], "updated_at": now}
        )
        return True
    except DuplicateKeyError:
        # Another worker created the lease first; retry the conditional update.
        return (
            database.recorder_leases.find_one_and_update(
                condition, update, return_document=ReturnDocument.AFTER
            )
            is not None
        )


def release_channel_slot(database, channel_id: str, claim_id: str) -> None:
    database.recorder_leases.update_one(
        {"_id": channel_id},
        {"$pull": {"claims": {"claim_id": claim_id}}},
    )


def requeue_claimed(database, recording: dict, claim_id: str, *, delay: int = 20) -> None:
    now = datetime.now(UTC)
    scheduled_end = recording.get("scheduled_end") or recording.get("end_time")
    if scheduled_end and scheduled_end <= now + timedelta(seconds=min_window_seconds(database)):
        database.recordings.update_one(
            {"_id": recording["_id"], "claim_id": claim_id},
            {
                "$set": {
                    "status": "failed",
                    "skip_reason": "overlap_wait_timeout",
                    "error": "no per-channel recording slot before the window closed",
                    "updated_at": now,
                }
            },
        )
        return
    database.recordings.update_one(
        {"_id": recording["_id"], "claim_id": claim_id},
        {
            "$set": {
                "status": "queued",
                "next_attempt_at": now + timedelta(seconds=delay),
            },
            "$unset": {"claim_id": "", "claimed_by": "", "heartbeat_at": ""},
        },
    )


def claim_recording(database, worker_id: str = WORKER_ID):
    from iptv_pilot.common.runtime import is_draining

    if is_draining(database, "recorder"):
        return None
    now = datetime.now(UTC)
    stale_before = now - timedelta(seconds=lease_seconds(database) * 2)
    claim_id = _claim_id()
    recording = database.recordings.find_one_and_update(
        {
            "capture_mode": {"$ne": "catchup"},
            "scheduled_start": {"$lte": now},
            "$expr": {
                "$gte": [
                    {"$ifNull": ["$scheduled_end", "$end_time"]},
                    now - timedelta(seconds=late_grace_seconds(database)),
                ]
            },
            "$and": [
                {
                    "$or": [
                        {"status": "queued"},
                        {
                            "$or": [
                                {"status": "recording", "heartbeat_at": {"$lte": stale_before}},
                                {
                                    "status": "recording",
                                    "heartbeat_at": {"$exists": False},
                                    "recording_started_at": {"$lte": stale_before},
                                },
                            ]
                        },
                    ]
                },
                {
                    "$or": [
                        {"next_attempt_at": None},
                        {"next_attempt_at": {"$lte": now}},
                    ]
                },
            ],
        },
        {
            "$set": {
                "status": "recording",
                "recording_started_at": now,
                "claim_id": claim_id,
                "claimed_by": worker_id,
                "heartbeat_at": now,
            },
            "$inc": {"attempt": 1},
        },
        sort=[("scheduled_start", 1)],
        return_document=ReturnDocument.AFTER,
    )
    return recording


def _mark_partial_if_late(database, recording: dict, now: datetime, claim_id: str) -> None:
    scheduled_start = recording.get("scheduled_start")
    if not scheduled_start:
        return
    starts = [p["started_at"] for p in recording.get("recording_parts", []) if p.get("started_at")]
    if recording.get("first_capture_started_at"):
        starts.append(recording["first_capture_started_at"])
    first_capture = min(starts, default=now)
    scheduled_late = max(0, int((first_capture - scheduled_start).total_seconds()))
    missing_head = max(0, int((first_capture - recording.get("start_time", scheduled_start)).total_seconds()))
    values = {
        "first_capture_started_at": first_capture,
        "schedule_late_seconds": scheduled_late,
        "missing_head_seconds": missing_head,
        "missed_seconds": scheduled_late,
        "partial": bool(recording.get("recording_parts") or missing_head > 5),
    }
    database.recordings.update_one(
        {"_id": recording["_id"], "claim_id": claim_id},
        {"$set": values},
    )
    recording.update(values)
    if scheduled_late > 5:
        logger.warning("recording starting late id=%s schedule_late_seconds=%s missing_head_seconds=%s",
                       recording["_id"], scheduled_late, missing_head)


def _ffmpeg_executable() -> str:
    configured = os.getenv("FFMPEG_BIN", "auto").strip()
    if configured not in {"", "auto"}:
        return configured
    override = os.getenv("IMAGEIO_FFMPEG_EXE")
    if override:
        return override
    system = shutil.which("ffmpeg")
    if system:
        return system
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def probe_media_duration(path: Path) -> float | None:
    """Return the real media duration in seconds, or None when it cannot be probed."""
    try:
        import av

        container = av.open(str(path))
        try:
            if container.duration:
                return container.duration / 1_000_000
        finally:
            container.close()
    except Exception:
        logger.warning("media duration probe failed path=%s", path, exc_info=True)
    return None


def _validate_captured_duration(path: Path, expected_seconds: int, database=None) -> float | None:
    """Reject captures that ended far too early, e.g. when the upstream stream hit EOF."""
    actual = probe_media_duration(path)
    if actual is None or expected_seconds < 60:
        return actual
    minimum_ratio = float(load_recording_runtime(database)["min_duration_ratio"])
    if actual < expected_seconds * minimum_ratio:
        raise RuntimeError(
            f"recording ended early: captured {actual:.1f}s of {expected_seconds}s"
        )
    return actual


def _epg_deviation_suspect(recording: dict, output_path: Path) -> bool:
    if recording.get("schedule_kind") == "channel_schedule":
        return False
    """Mark recordings whose real duration deviates >20% from the EPG-expected length."""
    end_time = recording.get("end_time")
    start_time = recording.get("start_time")
    if not end_time or not start_time:
        return False
    expected = (end_time - start_time).total_seconds()
    if expected <= 0:
        return False
    actual = probe_media_duration(output_path)
    if actual is None:
        return False
    deviation = abs(actual - expected) / expected
    if deviation > 0.2:
        logger.warning(
            "EPG time suspect id=%s expected=%.1fs actual=%.1fs deviation=%.1f%%",
            recording["_id"],
            expected,
            actual,
            deviation * 100,
        )
        return True
    return False


def _terminate_ffmpeg(proc: subprocess.Popen, *, graceful: bool) -> None:
    if proc.poll() is not None:
        return
    if graceful and os.name != "nt":
        try:
            proc.send_signal(signal.SIGINT)
            proc.wait(timeout=8)
            return
        except (OSError, subprocess.TimeoutExpired):
            pass
    try:
        proc.terminate()
        proc.wait(timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        try:
            proc.kill()
            proc.wait(timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            pass


def _build_ffmpeg_command(source_url: str, output_path: Path, duration: int) -> list[str]:
    return [
        _ffmpeg_executable(),
        "-hide_banner",
        "-loglevel",
        "warning",
        "-nostdin",
        "-y",
        "-rw_timeout",
        "15000000",
        "-i",
        source_url,
        "-t",
        str(duration),
        "-c",
        "copy",
        str(output_path),
    ]


def _capture_with_ffmpeg(
    source_url: str,
    output_path: Path,
    duration: int,
    *,
    stall_timeout: float | None = None,
    wall_clock_grace: float = 10.0,
) -> None:
    command = _build_ffmpeg_command(source_url, output_path, duration)
    effective_stall = float(
        stall_timeout
        if stall_timeout is not None
        else getattr(_CAPTURE_LOCAL, "stall_timeout", 45.0)
    )
    startup_limit = min(30.0, max(5.0, effective_stall))
    proc = subprocess.Popen(command, env=ffmpeg_environment(command[0]))
    started = time.monotonic()
    last_growth = started
    last_size = -1
    wall_deadline = started + max(1, int(duration)) + max(0.0, float(wall_clock_grace))
    try:
        while True:
            rc = proc.poll()
            if rc is not None:
                if rc != 0:
                    raise subprocess.CalledProcessError(rc, command)
                return
            now_mono = time.monotonic()
            try:
                current_size = output_path.stat().st_size if output_path.is_file() else 0
            except OSError:
                current_size = 0
            if current_size > last_size:
                last_size = current_size
                last_growth = now_mono
            if now_mono >= wall_deadline:
                logger.warning(
                    "ffmpeg reached wall-clock deadline; requesting graceful stop output=%s size=%s",
                    output_path,
                    max(0, last_size),
                )
                _terminate_ffmpeg(proc, graceful=True)
                return
            if last_size <= 0 and (now_mono - started) >= startup_limit:
                _terminate_ffmpeg(proc, graceful=False)
                raise StreamStalledError(
                    f"ffmpeg produced no data for {now_mono - started:.1f}s"
                )
            if last_size > 0 and (now_mono - last_growth) >= effective_stall:
                _terminate_ffmpeg(proc, graceful=False)
                raise StreamStalledError(
                    f"ffmpeg output stalled for {now_mono - last_growth:.1f}s at {last_size} bytes"
                )
            time.sleep(min(_CAPTURE_POLL_SECONDS, max(0.01, wall_deadline - now_mono)))
    finally:
        if proc.poll() is None:
            _terminate_ffmpeg(proc, graceful=False)


def _capture_with_pyav(source_url: str, output_path: Path, duration: int) -> None:
    command = [
        sys.executable,
        "-m",
        "iptv_pilot.recorder.capture",
        source_url,
        str(output_path),
        str(duration),
    ]
    subprocess.run(command, check=True, timeout=duration + 180)


def capture_stream(source_url: str, output_path: Path, scheduled_end: datetime, on_partial=None) -> str:
    """Capture a live stream, falling back to isolated PyAV when ffmpeg crashes."""
    initial_duration = max(1, int((scheduled_end - datetime.now(UTC)).total_seconds()))
    try:
        _capture_with_ffmpeg(source_url, output_path, initial_duration)
        return "ffmpeg"
    except Exception as ffmpeg_error:
        if on_partial:
            on_partial(output_path, "ffmpeg")
        output_path.unlink(missing_ok=True)
        remaining = max(1, int((scheduled_end - datetime.now(UTC)).total_seconds()))
        if remaining <= 1:
            raise RuntimeError(f"ffmpeg capture failed after recording window: {ffmpeg_error}") from ffmpeg_error
        logger.warning(
            "ffmpeg capture failed; switching to isolated PyAV remaining=%ss error=%s",
            remaining,
            ffmpeg_error,
        )
        try:
            _capture_with_pyav(source_url, output_path, remaining)
            return "pyav"
        except Exception as pyav_error:
            raise RuntimeError(
                f"ffmpeg capture failed ({ffmpeg_error}); PyAV fallback failed ({pyav_error})"
            ) from pyav_error


def _pinned_source(recording: dict) -> dict | None:
    """Return the source snapshotted for this recording, if any."""
    if not recording.get("source_url"):
        return None
    return {
        "source_id": recording.get("source_id"),
        "url": recording["source_url"],
        "kind": recording.get("source_kind"),
    }


def _resolve_recording_source(database, channel: dict) -> dict:
    """Resolve once at claim time; the URL is pinned for the whole recording."""
    from iptv_pilot.sources import resolver

    try:
        return resolver.resolve_recording_source(database, channel)
    except resolver.SourceUnavailable:
        # Legacy channels may not have migrated source documents yet.
        if channel.get("m3u_url"):
            return {
                "source_id": None,
                "url": channel["m3u_url"],
                "kind": channel.get("source"),
            }
        raise


def same_source_retries(database=None) -> int:
    """How many times to retry the pinned source before trying another one."""
    return int(load_recording_runtime(database)["source_retries"])


def max_source_switches(database=None) -> int:
    """Upper bound on how many different sources one task may try."""
    return int(load_recording_runtime(database)["max_source_switches"])


def _next_recording_source(database, recording: dict) -> dict | None:
    """Return an untried enabled source for the channel, ordered by recording health.

    Sources are offered in health-adjusted priority order and each one is tried
    once; the recorder never falls back to a source it already failed on.
    """
    from iptv_pilot.sources import resolver

    channel = database.channels.find_one({"channel_id": recording["channel_id"]})
    if not channel:
        return None
    tried = {str(value) for value in (recording.get("tried_source_ids") or [])}
    if recording.get("source_id"):
        tried.add(str(recording["source_id"]))
    current_url = recording.get("source_url")
    for row in resolver.recording_candidates(database, channel):
        if str(row.get("source_id")) in tried:
            continue
        if row.get("url") and row.get("url") == current_url:
            continue
        return row
    return None


def process_recording(database, recording: dict) -> None:
    claim_id = recording.get("claim_id")
    subscription_ids = recording.get("subscription_ids") or ([recording["subscription_id"]] if recording.get("subscription_id") else [])
    if subscription_ids and not database.subscriptions.find_one({"_id": {"$in": subscription_ids}, "enabled": True}, {"_id": 1}):
        database.recordings.update_one({"_id": recording["_id"], "claim_id": claim_id},
            {"$set": {"status": "cancelled", "skip_reason": "subscription_disabled", "updated_at": datetime.now(UTC)}})
        return
    encode_settings = load_encode_settings(database)
    channel = database.channels.find_one({"channel_id": recording["channel_id"], "enabled": True, "disabled": {"$ne": True}})
    if not channel:
        raise RuntimeError(f"no enabled stream URL for channel {recording['channel_id']}")
    source = _pinned_source(recording) or _resolve_recording_source(database, channel)
    if not source.get("url"):
        raise RuntimeError(f"no enabled stream URL for channel {recording['channel_id']}")
    if not recording.get("source_url"):
        database.recordings.update_one(
            {"_id": recording["_id"], "claim_id": claim_id},
            {
                "$set": {
                    "source_id": source.get("source_id"),
                    "source_url": source["url"],
                    "source_kind": source.get("kind"),
                }
            },
        )
        recording.update(
            {"source_id": source.get("source_id"), "source_url": source["url"], "source_kind": source.get("kind")}
        )
    now = datetime.now(UTC)
    _mark_partial_if_late(database, recording, now, claim_id)
    recording["timeline_origin"] = recording.get("timeline_origin") or now
    scheduled_end = recording.get("scheduled_end") or recording["end_time"]
    duration = max(1, int((scheduled_end - now).total_seconds()))
    channel_dir = RECORDING_ROOT / safe_name(recording["channel_id"])
    channel_dir.mkdir(parents=True, exist_ok=True)
    filename = (
        f"{safe_name(recording['program_title'])}_{recording['start_time']:%Y%m%d_%H%M}_"
        f"{str(recording['_id'])[-8:]}_{claim_id[:8]}.ts"
    )
    output_path = channel_dir / filename
    temporary_path = output_path.with_suffix(".part.ts")
    logger.info(
        "recording started id=%s worker=%s claim=%s output=%s duration=%s source=%s",
        recording["_id"],
        recording.get("claimed_by") or "unknown",
        claim_id,
        output_path,
        duration,
        source.get("source_id") or "legacy",
    )
    database.recordings.update_one(
        {"_id": recording["_id"], "claim_id": claim_id},
        {"$set": {"capture_started_at": now, "timeline_origin": recording["timeline_origin"],
                   "capture_temporary_path": str(temporary_path), "capture_output_path": str(output_path)}},
    )
    temporary_path.unlink(missing_ok=True)
    recording["capture_started_at"] = now
    observer = None
    if (load_live_analysis(database)["live_asr_enabled"] and recording.get("asr_enabled", True)
            and recording.get("live_asr_enabled", True) and recording.get("asr_state") != "done"
            and not recording.get("recording_parts")):
        try:
            from iptv_pilot.recorder.live_audio import LiveAudio

            observer = LiveAudio(database, recording, temporary_path, _ffmpeg_executable())
            observer.start()
        except Exception:
            logger.warning("live ASR setup unavailable; recording continues", exc_info=True)
            observer = None
    try:
        from iptv_pilot.recorder.partials import (
            coverage_metrics,
            part_metadata,
            report_source,
            save_partial,
        )
        from iptv_pilot.sources.resolver import is_recording_degraded

        runtime_cfg = load_recording_runtime(database)
        _CAPTURE_LOCAL.stall_timeout = float(runtime_cfg["capture_stall_timeout_seconds"])
        attempt_start = [now]
        in_place_round = 0
        window_total = recording.get("window_seconds")
        if window_total is None:
            start = recording.get("scheduled_start")
            if start:
                window_total = (scheduled_end - start).total_seconds()

        def preserve(path, method):
            nonlocal observer
            if observer:
                observer.finish(False)
                observer = None
            tag = f"{method}:{in_place_round}" if in_place_round else method
            save_partial(database, recording, path, attempt_start[0], tag)
            try:
                report_source(database, recording, False, attempt_key=tag)
            except Exception:
                logger.warning("source recording health update deferred")
            attempt_start[0] = datetime.now(UTC)

        while True:
            try:
                temporary_path.unlink(missing_ok=True)
                capture_method = capture_stream(source["url"], temporary_path, scheduled_end, on_partial=preserve)
                if observer:
                    try:
                        observer.finish(True)
                    except Exception:
                        logger.warning("live ASR seal failed; recording continues", exc_info=True)
                        database.recordings.update_one({"_id": recording["_id"], "claim_id": claim_id},
                                                       {"$set": {"live_state": "fallback"}})
                    observer = None
                size = temporary_path.stat().st_size
                minimum = int(load_recording_runtime(database)["min_bytes"])
                if size < minimum:
                    raise RuntimeError(f"recording too small: {size} bytes")
                requested = max(1, int((scheduled_end - attempt_start[0]).total_seconds()))
                actual_duration = _validate_captured_duration(temporary_path, requested, database)
                break
            except Exception as exc:
                if observer:
                    try:
                        observer.finish(False)
                    except Exception:
                        logger.warning("live ASR abort failed", exc_info=True)
                    observer = None
                tag = f"interrupted:{in_place_round}" if in_place_round else "interrupted"
                try:
                    save_partial(database, recording, temporary_path, attempt_start[0], tag)
                except Exception:
                    logger.warning("could not register partial recording; artifact retained", exc_info=True)
                temporary_path.unlink(missing_ok=True)
                if not isinstance(exc, OSError):
                    try:
                        report_source(database, recording, False, attempt_key=tag)
                    except Exception:
                        logger.warning("source recording health update deferred")

                still_owned = database.recordings.find_one({"_id": recording["_id"], "claim_id": claim_id}, {"_id": 1})
                remaining = (scheduled_end - datetime.now(UTC)).total_seconds()
                needed = max(min_window_seconds(database), (window_total or 0) * retry_min_fraction(database))
                if not still_owned or remaining <= needed:
                    raise

                attempts_on_source = int(recording.get("source_attempts", 0)) + 1
                switches = int(recording.get("source_switches", 0))
                retry_count = int(recording.get("retry_count", 0)) + 1
                runtime_now = load_recording_runtime(database)
                maximum = int(runtime_now["max_retries"])
                tried = list(recording.get("tried_source_ids") or [])
                if recording.get("source_id") and str(recording["source_id"]) not in tried:
                    tried.append(str(recording["source_id"]))

                switch_to = None
                skip_same_source = isinstance(exc, StreamStalledError)
                if not skip_same_source and recording.get("source_id"):
                    current_doc = database.sources.find_one({"source_id": recording["source_id"]})
                    if current_doc and is_recording_degraded(current_doc, int(runtime_now["source_min_health_score"])):
                        skip_same_source = True
                budget_left = (not skip_same_source) and (attempts_on_source <= same_source_retries(database))
                if not budget_left and switches < max_source_switches(database):
                    switch_to = _next_recording_source(database, recording)
                    budget_left = switch_to is not None
                if not budget_left and skip_same_source and attempts_on_source <= same_source_retries(database):
                    # No healthier alternative available; fall back to same-source retry.
                    budget_left = True
                if budget_left and (retry_count + switches) > maximum + max_source_switches(database):
                    budget_left = False
                if not budget_left:
                    raise

                in_place_round += 1
                if switch_to is not None:
                    source = switch_to
                    patch = {
                        "source_id": switch_to.get("source_id"),
                        "source_url": switch_to["url"],
                        "source_kind": switch_to.get("kind"),
                        "source_attempts": 0,
                        "source_switches": switches + 1,
                        "tried_source_ids": tried,
                        "source_switched_at": datetime.now(UTC),
                        "source_switched_reason": str(exc)[:200],
                        "retry_count": 0,
                    }
                    recording.update(patch)
                    database.recordings.update_one({"_id": recording["_id"], "claim_id": claim_id}, {"$set": patch})
                    logger.warning(
                        "in-place source switch id=%s switch=%s/%s to source=%s",
                        recording["_id"],
                        switches + 1,
                        max_source_switches(database),
                        switch_to.get("source_id") or switch_to["url"][:60],
                    )
                    if IN_PLACE_SWITCH_DELAY > 0:
                        time.sleep(IN_PLACE_SWITCH_DELAY)
                else:
                    patch = {"source_attempts": attempts_on_source, "retry_count": retry_count, "tried_source_ids": tried}
                    recording.update(patch)
                    database.recordings.update_one({"_id": recording["_id"], "claim_id": claim_id}, {"$set": patch})
                    logger.warning(
                        "in-place source retry id=%s attempt=%s/%s error=%s",
                        recording["_id"],
                        attempts_on_source,
                        same_source_retries(database),
                        str(exc)[:160],
                    )
                    if IN_PLACE_RETRY_DELAY > 0:
                        time.sleep(IN_PLACE_RETRY_DELAY)
                attempt_start[0] = datetime.now(UTC)

        epg_suspect = False if recording.get("recording_parts") else _epg_deviation_suspect(recording, temporary_path)
        temporary_path.replace(output_path)
        latest = database.recordings.find_one({"_id": recording["_id"], "claim_id": claim_id}, {"recording_parts": 1})
        if latest and latest.get("recording_parts"):
            recording["recording_parts"] = latest["recording_parts"]
        final_duration_sec = int(round(actual_duration)) if actual_duration else duration
        final_size_bytes = size
        if recording.get("recording_parts"):
            part = part_metadata(recording, output_path, attempt_start[0], actual_duration or duration, capture_method)
            database.recordings.update_one({"_id": recording["_id"], "claim_id": claim_id},
                                          {"$push": {"recording_parts": part}})
            recording["recording_parts"] = [*recording["recording_parts"], part]
            readable = [p for p in recording["recording_parts"] if p.get("path") and Path(p["path"]).is_file()]
            if not readable:
                readable = list(recording["recording_parts"])
            final_duration_sec = int(round(sum(float(p.get("duration") or 0) for p in readable)))
            final_size_bytes = sum(int(p.get("size_bytes") or 0) for p in readable)
            incomplete = True
            coverage_fields = coverage_metrics(recording)
        else:
            # Only the final attempt survived. Exclude optional padding from coverage.
            start = recording.get("start_time") or recording.get("scheduled_start") or now
            end = min(scheduled_end, recording.get("end_time") or scheduled_end)
            missing_head = max(0, int((attempt_start[0] - start).total_seconds()))
            missing_tail = actual_duration is not None and (
                (end - attempt_start[0]).total_seconds() - actual_duration > 5
            )
            incomplete = missing_head > 5 or missing_tail
            coverage_fields = {"missing_head_seconds": missing_head}
        owned = database.recordings.update_one(
            {"_id": recording["_id"], "claim_id": claim_id},
            [{
                "$set": {
                    "status": {"$cond": [{"$eq": ["$asr_state", "done"]},
                        {"$switch": {"branches": [
                            {"case": {"$eq": ["$summary_state", "done"]}, "then": "summarized"},
                            {"case": {"$eq": ["$summary_state", "failed"]}, "then": "summary_failed"},
                            {"case": {"$eq": ["$summary_state", "finalizing"]}, "then": "summarizing"}],
                            "default": "asr_done"}}, "completed"]},
                    "capture_state": "partial" if incomplete else "completed",
                    "file_path": str(output_path),
                    "asr_source_path": str(output_path),
                    "duration_sec": final_duration_sec,
                    "size_bytes": final_size_bytes,
                    "partial": incomplete,
                    **coverage_fields,
                    "capture_method": capture_method,
                    "capture_started_at": now,
                    "capture_ended_at": datetime.now(UTC),
                    "completed_at": datetime.now(UTC),
                    "next_attempt_at": None,
                    "error": None,
                    "skip_reason": None,
                    "epg_time_suspect": epg_suspect,
                    "encode_status": "pending" if encode_settings.get("enabled") else "disabled",
                    "encode_retry_count": 0,
                    "next_encode_attempt_at": None,
                }
            }],
        )
        if owned.matched_count == 0:
            logger.warning(
                "claim lost before publish id=%s claim=%s; leaving capture at %s",
                recording["_id"],
                claim_id,
                output_path,
            )
        else:
            try:
                report_source(database, recording, True, actual_duration or duration)
            except Exception:
                logger.warning("source recording health update deferred")
    except Exception:
        if observer:
            try:
                observer.finish(False)
            except Exception:
                logger.warning("live ASR abort failed", exc_info=True)
        try:
            from iptv_pilot.recorder.partials import save_partial

            save_partial(database, recording, temporary_path, attempt_start[0])
        except Exception:
            logger.warning("could not register partial recording; artifact retained", exc_info=True)
        raise
    finally:
        if hasattr(_CAPTURE_LOCAL, "stall_timeout"):
            delattr(_CAPTURE_LOCAL, "stall_timeout")


def handle_failure(database, recording: dict, error: Exception) -> None:
    """Retry the pinned source once, then rotate to an untried source.

    A short capture or a transient upstream error is often specific to one
    line, so the first retry keeps the same URL. Only after that does the
    recorder move to the next enabled source for the channel, which avoids
    stitching together feeds that differ in delay or content.
    """
    claim_id = recording.get("claim_id")
    try:
        from iptv_pilot.recorder.partials import report_source

        if not isinstance(error, OSError):
            report_source(database, recording, False)
    except Exception:
        logger.warning("source recording health update deferred")
    retry_count = int(recording.get("retry_count", 0)) + 1
    runtime = load_recording_runtime(database)
    maximum = int(runtime["max_retries"])
    update = {
        "retry_count": retry_count,
        "error": str(error)[:2000],
        "updated_at": datetime.now(UTC),
        "capture_ended_at": datetime.now(UTC),
    }
    scheduled_end = recording.get("scheduled_end") or recording.get("end_time") or datetime.now(UTC)
    now = datetime.now(UTC)
    window_total = recording.get("window_seconds")
    if window_total is None:
        start = recording.get("scheduled_start")
        if start:
            window_total = (scheduled_end - start).total_seconds()
    remaining = (scheduled_end - now).total_seconds()
    needed = max(min_window_seconds(database), (window_total or 0) * retry_min_fraction(database))
    window_ok = remaining > needed

    # ``source_attempts`` counts failures on the *current* source; it is what
    # decides when to rotate. ``retry_count`` is the lifetime counter and only
    # bounds total work, so it must not gate the rotation decision.
    attempts_on_source = int(recording.get("source_attempts", 0)) + 1
    switches = int(recording.get("source_switches", 0))
    tried = list(recording.get("tried_source_ids") or [])
    if recording.get("source_id") and str(recording["source_id"]) not in tried:
        tried.append(str(recording["source_id"]))

    switch_to = None
    exhausted_sources = False
    budget_left = attempts_on_source <= same_source_retries(database)
    if window_ok and not budget_left and switches < max_source_switches(database):
        switch_to = _next_recording_source(database, recording)
        if switch_to is None:
            exhausted_sources = True
        budget_left = switch_to is not None

    # A rotation resets the per-source counter, so cap the lifetime total too:
    # otherwise a channel with several backups could retry every source twice.
    total_attempts = retry_count + switches
    if window_ok and budget_left and total_attempts > maximum + max_source_switches(database):
        budget_left = False
        exhausted_sources = False

    if window_ok and budget_left:
        if switch_to is not None:
            update.update(
                {
                    "source_id": switch_to.get("source_id"),
                    "source_url": switch_to["url"],
                    "source_kind": switch_to.get("kind"),
                    "source_attempts": 0,
                    "source_switches": switches + 1,
                    "tried_source_ids": tried,
                    "source_switched_at": now,
                    "source_switched_reason": str(error)[:200],
                    "retry_count": 0,
                }
            )
            logger.warning(
                "recording source exhausted id=%s switch=%s/%s to source=%s",
                recording["_id"],
                switches + 1,
                max_source_switches(database),
                switch_to.get("source_id") or switch_to["url"][:60],
            )
        else:
            update["source_attempts"] = attempts_on_source
            update["tried_source_ids"] = tried

    if window_ok and budget_left:
        delay = (int(runtime["retry_switch_delay_seconds"]) if switch_to
                 else retry_delay_seconds(str(error), database))
        update.update({"status": "queued", "next_attempt_at": now + timedelta(seconds=delay)})
        update["retry_window_remaining"] = int(remaining)
        result = database.recordings.update_one(
            {"_id": recording["_id"], "claim_id": claim_id},
            {
                "$set": update,
                "$unset": {"claim_id": "", "claimed_by": "", "heartbeat_at": ""},
            },
        )
    else:
        update["status"] = "failed"
        if exhausted_sources:
            # Every enabled source for the channel has now failed.
            update["skip_reason"] = "sources_exhausted"
        elif not window_ok:
            update["skip_reason"] = ("window_expired" if remaining <= min_window_seconds(database)
                                     else "insufficient_window")
        else:
            update["skip_reason"] = "retry_exhausted"
        update["retry_window_remaining"] = int(max(0, remaining))
        result = database.recordings.update_one(
            {"_id": recording["_id"], "claim_id": claim_id},
            {"$set": update},
        )
    if result.matched_count == 0:
        logger.warning(
            "ignoring failure from stale claim id=%s claim=%s",
            recording["_id"],
            claim_id,
        )
        return
    if update.get("status") == "failed" and recording.get("recording_parts"):
        from iptv_pilot.recorder.partials import publish_partial

        publish_partial(database, recording, error)
    logger.exception("recording failed id=%s retry=%s/%s", recording["_id"], retry_count, maximum)


def run_recording(database, recording: dict, heartbeat: RecordingHeartbeat) -> None:
    claim_id = recording["claim_id"]
    channel_id = recording["channel_id"]
    if not acquire_channel_slot(database, recording, claim_id):
        requeue_claimed(database, recording, claim_id)
        logger.info("channel busy, requeued id=%s channel=%s", recording["_id"], channel_id)
        return
    heartbeat.register(claim_id, recording["_id"], channel_id)
    try:
        process_recording(database, recording)
    except Exception as exc:
        handle_failure(database, recording, exc)
    finally:
        heartbeat.unregister(claim_id)
        release_channel_slot(database, channel_id, claim_id)


def sweep_stale(database) -> None:
    """Recover abandoned claims and expire recordings whose window has closed."""
    now = datetime.now(UTC)
    grace = late_grace_seconds(database)
    stale_before = now - timedelta(seconds=lease_seconds(database) * 2)
    maximum = int(load_recording_runtime(database)["max_retries"])
    for recording in database.recordings.find(
        {
            "status": "recording",
            "$or": [
                {"heartbeat_at": {"$lte": stale_before}},
                {"heartbeat_at": {"$exists": False}, "recording_started_at": {"$lte": stale_before}},
            ],
        }
    ):
        claim_id = recording.get("claim_id")
        if recording.get("capture_temporary_path"):
            try:
                from iptv_pilot.recorder.partials import save_partial

                artifact = Path(recording["capture_temporary_path"])
                if not artifact.exists() and recording.get("capture_output_path"):
                    artifact = Path(recording["capture_output_path"])
                save_partial(database, recording, artifact,
                             recording.get("capture_started_at") or now, "worker_lost")
            except Exception:
                logger.warning("stale capture artifact recovery deferred")
        scheduled_end = recording.get("scheduled_end") or recording.get("end_time")
        if recording.get("capture_mode") != "catchup" and scheduled_end and scheduled_end < now - timedelta(seconds=grace):
            database.recordings.update_one(
                {"_id": recording["_id"], "claim_id": claim_id},
                {
                    "$set": {
                        "status": "failed",
                        "skip_reason": "window_expired",
                        "error": "recording window expired while worker was unresponsive",
                        "updated_at": now,
                    }
                },
            )
            continue
        retry_count = int(recording.get("retry_count", 0))
        if retry_count < maximum:
            database.recordings.update_one(
                {"_id": recording["_id"], "claim_id": claim_id},
                {
                    "$set": {
                        "status": "queued",
                        "next_attempt_at": now + timedelta(seconds=15),
                        "retry_count": retry_count + 1,
                        "updated_at": now,
                    },
                    "$unset": {"claim_id": "", "claimed_by": "", "heartbeat_at": ""},
                },
            )
            logger.warning("recovered stale claim id=%s previous=%s", recording["_id"], claim_id)
        else:
            database.recordings.update_one(
                {"_id": recording["_id"], "claim_id": claim_id},
                {
                    "$set": {
                        "status": "failed",
                        "error": "worker heartbeat lost",
                        "skip_reason": "claim_lost",
                        "updated_at": now,
                    }
                },
            )
    database.recordings.update_many(
        {
            "status": "queued",
            "capture_mode": {"$ne": "catchup"},
            "$expr": {
                "$lt": [
                    {"$ifNull": ["$scheduled_end", "$end_time"]},
                    now - timedelta(seconds=grace),
                ]
            },
        },
        {
            "$set": {
                "status": "failed",
                "skip_reason": "window_expired",
                "error": "recording window expired before a worker was available",
                "updated_at": now,
            }
        },
    )
    database.recorder_leases.delete_many({"claims": {"$size": 0}})
    from iptv_pilot.recorder.partials import publish_partial

    for recording in database.recordings.find({"status": "failed", "has_saved_parts": True}):
        publish_partial(database, recording, recording.get("error", "capture interrupted"))


def run_once(database) -> None:
    """Claim and record one item synchronously; retained for tests and scripts."""
    recording = claim_recording(database)
    if not recording:
        return
    if not acquire_channel_slot(database, recording, recording["claim_id"]):
        requeue_claimed(database, recording, recording["claim_id"])
        return
    try:
        process_recording(database, recording)
    except Exception as exc:
        handle_failure(database, recording, exc)
    finally:
        release_channel_slot(database, recording["channel_id"], recording["claim_id"])


def main() -> None:
    from iptv_pilot.recorder.catchup import claim_catchup_recording, run_catchup_recording
    from iptv_pilot.settings import load_catchup

    configure_logging()
    database = connect_database()
    concurrency = recording_concurrency(database)
    catchup_concurrency = max(1, min(2, int(load_catchup(database)["job_concurrency"])))
    poll = float(load_recording_runtime(database)["poll_seconds"])
    logger.info(
        "recorder starting worker=%s concurrency=%s catchup_concurrency=%s max_per_channel=%s poll=%ss",
        WORKER_ID,
        concurrency,
        catchup_concurrency,
        max_per_channel(concurrency, database),
        poll,
    )
    heartbeat = RecordingHeartbeat(database)
    heartbeat.start()
    sweep_stale(database)
    watch_stop = threading.Event()
    watch_thread = None
    if watch_enabled():
        from iptv_pilot.watch.capture import run as watch_capture

        watch_thread = threading.Thread(target=watch_capture,
                                        args=(database, _ffmpeg_executable, watch_stop),
                                        name="watch-capture", daemon=True)
        watch_thread.start()
    with (
        ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="recording") as pool,
        ThreadPoolExecutor(max_workers=catchup_concurrency, thread_name_prefix="catchup") as catchup_pool,
    ):
        futures = set()
        catchup_futures = set()
        last_sweep = time.monotonic()
        try:
            while True:
                finished = {future for future in futures if future.done()}
                futures -= finished
                for future in finished:
                    try:
                        future.result()
                    except Exception:
                        logger.exception("recording worker crashed")
                finished_catchup = {future for future in catchup_futures if future.done()}
                catchup_futures -= finished_catchup
                for future in finished_catchup:
                    try:
                        future.result()
                    except Exception:
                        logger.exception("catchup worker crashed")
                while len(futures) < concurrency:
                    recording = claim_recording(database, WORKER_ID)
                    if not recording:
                        break
                    futures.add(pool.submit(run_recording, database, recording, heartbeat))
                while len(catchup_futures) < catchup_concurrency:
                    catchup_rec = claim_catchup_recording(database, WORKER_ID)
                    if not catchup_rec:
                        break
                    catchup_futures.add(catchup_pool.submit(run_catchup_recording, database, catchup_rec))
                if time.monotonic() - last_sweep >= 30:
                    sweep_stale(database)
                    last_sweep = time.monotonic()
                time.sleep(float(load_recording_runtime(database)["poll_seconds"]))
        finally:
            watch_stop.set()
            if watch_thread:
                watch_thread.join(timeout=5)
            heartbeat.stop()
            for future in futures:
                future.result()
            for future in catchup_futures:
                future.result()


if __name__ == "__main__":
    main()
