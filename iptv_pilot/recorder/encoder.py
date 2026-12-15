"""Transcode completed recordings to a smaller browser-playable MP4.

The recorder captures MPEG-TS and this worker can publish H.264/AAC MP4 while
ASR continues reading its immutable source. Original retirement waits for ASR
to finish and for cross-process reader leases to drain.

Supports Intel VAAPI hardware transcoding (full HW decode+scale+encode with
automatic fallback to SW decode + VAAPI encode and bounded-thread CPU libx264),
off-peak schedule windows, POSIX nice deprioritization, and anti-bloat guards.

Claiming uses the same fencing pattern as the recorder: a ``claim_id`` guards
every terminal update, and a stale ``encode_heartbeat_at`` lets another worker
take over if this one dies mid-transcode.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pymongo import ReturnDocument

from iptv_pilot.common.db import configure_logging, connect_database
from iptv_pilot.common.ffmpeg import ffmpeg_environment
from iptv_pilot.common.media_refs import MediaReader, reap_originals
from iptv_pilot.recorder.encoding import (
    DEFAULT_CPU_THREADS,
    DEFAULT_NICE,
    DEFAULT_VAAPI_DEVICE,
    encode_window_label,
    in_encode_window,
    load_settings,
)
from iptv_pilot.recorder.lifecycle import media_lifecycle_loop
from iptv_pilot.settings import load_recording_runtime

logger = logging.getLogger(__name__)
WORKER_ID = f"{socket.gethostname()}:{os.getpid()}"
_VAAPI_PROBE_CACHE: dict[tuple[str, str], bool] = {}


def _env_int(name: str, default: int, minimum: int = 1, maximum: int | None = None) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError:
        value = default
    value = max(minimum, value)
    return min(maximum, value) if maximum is not None else value


def encode_concurrency(database=None) -> int:
    return int(load_recording_runtime(database)["encode_concurrency"])


def lease_seconds(database=None) -> int:
    return int(load_recording_runtime(database)["encode_lease_seconds"])


def encode_poll_seconds(database=None) -> float:
    return float(load_recording_runtime(database)["encode_poll_seconds"])


def _ffmpeg_executable() -> str:
    configured = os.getenv("FFMPEG_BIN", "auto").strip()
    if configured not in {"", "auto"}:
        return configured
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def _vaapi_available(executable: str, device: str) -> bool:
    key = (executable, device)
    cached = _VAAPI_PROBE_CACHE.get(key)
    if cached is not None:
        return cached
    if not device or not os.path.exists(device) or not os.access(device, os.R_OK | os.W_OK):
        _VAAPI_PROBE_CACHE[key] = False
        return False
    try:
        completed = subprocess.run(
            [executable, "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            timeout=15,
            env=ffmpeg_environment(executable),
        )
        available = completed.returncode == 0 and "h264_vaapi" in (completed.stdout or "")
    except Exception:
        available = False
    _VAAPI_PROBE_CACHE[key] = available
    return available


def resolve_encode_modes(settings: dict, executable: str | None = None) -> list[str]:
    """Return ordered transcode modes to attempt for a job."""
    backend = str(settings.get("backend") or "auto").strip().lower()
    if backend == "cpu":
        return ["cpu"]
    exe = executable or _ffmpeg_executable()
    device = str(settings.get("vaapi_device") or DEFAULT_VAAPI_DEVICE).strip()
    if _vaapi_available(exe, device):
        return ["vaapi_full", "vaapi_swdec", "cpu"]
    if backend == "vaapi":
        logger.warning(
            "VAAPI backend requested but unavailable (device=%s ffmpeg=%s); falling back to CPU",
            device,
            exe,
        )
    return ["cpu"]


def _cpu_threads_from(settings: dict) -> int:
    raw = settings.get("cpu_threads")
    if raw is None:
        return DEFAULT_CPU_THREADS
    try:
        return max(0, min(16, int(raw)))
    except (TypeError, ValueError):
        return DEFAULT_CPU_THREADS


def _nice_from(settings: dict) -> int:
    raw = settings.get("nice")
    if raw is None:
        return DEFAULT_NICE
    try:
        return max(0, min(19, int(raw)))
    except (TypeError, ValueError):
        return DEFAULT_NICE


def _nice_preexec(nice_value: int):
    if nice_value <= 0 or not hasattr(os, "nice"):
        return None

    def _apply() -> None:
        try:
            os.nice(nice_value)
        except OSError:
            pass

    return _apply


def encode_command(source: Path, output: Path, settings: dict, *, mode: str = "cpu") -> list[str]:
    """Build the ffmpeg command for a capped-resolution MP4 rewrite.

    Audio is always re-encoded to AAC: IPTV transport streams commonly carry
    MP2 audio, which cannot be muxed into MP4.
    """
    exe = _ffmpeg_executable()
    height = int(settings.get("height") or 0)
    crf = int(settings.get("crf") or 26)
    threads = _cpu_threads_from(settings)
    device = str(settings.get("vaapi_device") or DEFAULT_VAAPI_DEVICE).strip()

    if mode == "vaapi_full":
        vf = f"scale_vaapi=w=-2:h=min({height}\\,ih):format=nv12" if height > 0 else "scale_vaapi=format=nv12"
        return [
            exe,
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-y",
            "-hwaccel",
            "vaapi",
            "-hwaccel_device",
            device,
            "-hwaccel_output_format",
            "vaapi",
            "-i",
            str(source),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-vf",
            vf,
            "-c:v",
            "h264_vaapi",
            "-rc_mode",
            "CQP",
            "-qp",
            str(crf),
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-max_muxing_queue_size",
            "4096",
            "-movflags",
            "+faststart",
            "-f",
            "mp4",
            str(output),
        ]

    if mode == "vaapi_swdec":
        vf = (
            f"format=nv12,hwupload,scale_vaapi=w=-2:h=min({height}\\,ih):format=nv12"
            if height > 0
            else "format=nv12,hwupload"
        )
        command = [
            exe,
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-y",
            "-vaapi_device",
            device,
        ]
        if threads > 0:
            command += ["-threads", str(threads)]
        command += [
            "-i",
            str(source),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-vf",
            vf,
            "-c:v",
            "h264_vaapi",
            "-rc_mode",
            "CQP",
            "-qp",
            str(crf),
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-max_muxing_queue_size",
            "4096",
            "-movflags",
            "+faststart",
            "-f",
            "mp4",
            str(output),
        ]
        return command

    command = [
        exe,
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-y",
    ]
    if threads > 0:
        command += ["-threads", str(threads)]
    command += [
        "-i",
        str(source),
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
    ]
    if height > 0:
        # -2 keeps the width even (required by yuv420p). `min(...,ih)` caps the
        # height without upscaling SD channels, which would only cost bitrate.
        # The comma is escaped because ffmpeg parses the filtergraph itself.
        command += ["-vf", f"scale=-2:min({height}\\,ih)"]
    command += [
        "-c:v",
        "libx264",
    ]
    if threads > 0:
        # Output-side -threads bounds libx264 worker threads; input-side only
        # bounds decoding.
        command += ["-threads", str(threads)]
    command += [
        "-preset",
        settings.get("preset") or "veryfast",
        "-crf",
        str(crf),
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        # IPTV transport streams often interleave badly damaged packets; ffmpeg
        # aborts with "Too many packets buffered for output stream" unless the
        # muxing queue is allowed to grow.
        "-max_muxing_queue_size",
        "4096",
        "-movflags",
        "+faststart",
        "-f",
        "mp4",
        str(output),
    ]
    return command


def remux_command(source: Path, output: Path) -> list[str]:
    """Copy video untouched and re-encode audio to AAC for browser MP4 playback."""
    return [
        _ffmpeg_executable(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-y",
        "-i",
        str(source),
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-max_muxing_queue_size",
        "4096",
        "-movflags",
        "+faststart",
        "-f",
        "mp4",
        str(output),
    ]


def _run_ffmpeg(command: list[str], *, timeout: int, nice_value: int) -> None:
    kwargs: dict = {
        "check": True,
        "capture_output": True,
        "text": True,
        "timeout": timeout,
        "env": ffmpeg_environment(command[0]),
    }
    preexec = _nice_preexec(nice_value)
    if preexec is not None:
        kwargs["preexec_fn"] = preexec
    try:
        subprocess.run(command, **kwargs)
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or "").strip()
        if detail:
            raise RuntimeError(f"ffmpeg exit {exc.returncode}: {detail[-600:]}") from exc
        raise


def probe_duration(path: Path) -> float | None:
    """Read the container duration from ffmpeg's header probe.

    ``ffprobe`` is not shipped with imageio-ffmpeg, and the encoder image does
    not install PyAV, so parse the ``Duration:`` line ffmpeg prints while
    reading only the container header.
    """
    try:
        completed = subprocess.run(
            [_ffmpeg_executable(), "-hide_banner", "-nostdin", "-i", str(path)],
            capture_output=True,
            text=True,
            timeout=60,
            env=ffmpeg_environment(_ffmpeg_executable()),
        )
    except Exception:
        logger.warning("encode duration probe failed path=%s", path, exc_info=True)
        return None
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", completed.stderr or "")
    if not match:
        return None
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def claim_job(database):
    """Claim sealed recordings independently of the ASR/summary pipeline."""
    from iptv_pilot.common.runtime import is_draining

    if is_draining(database, "encoder"):
        return None
    now = datetime.now(UTC)
    stale_before = now - timedelta(seconds=lease_seconds(database))
    claim_id = uuid.uuid4().hex
    job = database.recordings.find_one_and_update(
        {
            "file_path": {"$exists": True},
            "status": {"$in": ["completed", "asr_processing", "asr_done", "summarizing", "summarized", "asr_failed", "summary_failed"]},
            "$and": [
                {
                    "$or": [
                        {"encode_status": "pending"},
                        {
                            "encode_status": "encoding",
                            "encode_heartbeat_at": {"$lte": stale_before},
                        },
                    ]
                },
                {
                    "$or": [
                        # Equality to None matches both explicit null and a
                        # missing field. Newly completed/reclaimed jobs store
                        # null to mean there is no retry delay.
                        {"next_encode_attempt_at": None},
                        {"next_encode_attempt_at": {"$lte": now}},
                    ]
                },
            ],
        },
        {
            "$set": {
                "encode_status": "encoding",
                "encode_claim_id": claim_id,
                "encode_worker": WORKER_ID,
                "encode_started_at": now,
                "encode_heartbeat_at": now,
            }
        },
        sort=[("completed_at", -1), ("_id", -1)],
        return_document=ReturnDocument.AFTER,
    )
    return job


def output_path_for(source: Path) -> Path:
    return source.with_suffix(".mp4")


def _fail(database, recording: dict, claim_id: str | None, error: str) -> None:
    retry_count = int(recording.get("encode_retry_count", 0)) + 1
    maximum = int(load_recording_runtime(database)["encode_max_retries"])
    update = {
        "encode_retry_count": retry_count,
        "encode_error": error[:2000],
        "encode_heartbeat_at": datetime.now(UTC),
    }
    if retry_count <= maximum:
        update["encode_status"] = "pending"
        update["next_encode_attempt_at"] = datetime.now(UTC) + timedelta(minutes=10)
    else:
        # A failed encode must never block ASR or the summary pipeline.
        update["encode_status"] = "failed"
        update["next_encode_attempt_at"] = None
    database.recordings.update_one(
        {"_id": recording["_id"], "encode_claim_id": claim_id},
        {"$set": update},
    )
    logger.warning(
        "encoding failed id=%s retry=%s/%s error=%s",
        recording["_id"],
        retry_count,
        maximum,
        error,
    )


def encode_recording(database, recording: dict, settings: dict) -> None:
    if recording.get("recording_parts"):
        _encode_multipart_recording(database, recording, settings)
        reap_originals(database)
        return
    source = recording["file_path"]
    if Path(source).suffix.lower() not in {".mp4", ".m4v"}:
        database.recordings.update_one({"_id": recording["_id"], "encode_claim_id": recording.get("encode_claim_id")},
            [{"$set": {"asr_source_path": {"$ifNull": ["$asr_source_path", source]},
                       "original_file_path": {"$ifNull": ["$original_file_path", source]},
                       "keep_original": bool(settings.get("keep_original"))}}])
    with MediaReader(database, source):
        _encode_recording(database, recording, settings)
    reap_originals(database)


def _encode_part(
    database,
    recording_id,
    source: Path,
    settings: dict,
    *,
    fallback_duration: float = 0.0,
    existing_mp4: Path | None = None,
) -> dict:
    """Encode a single part file to MP4, or reuse a valid sibling MP4."""
    if source.suffix.lower() in {".mp4", ".m4v"}:
        size = source.stat().st_size
        return {
            "status": "already_mp4",
            "path": source,
            "size_bytes": size,
            "original_size_bytes": size,
            "duration": fallback_duration or probe_duration(source) or 0.0,
            "backend": "already_mp4",
            "seconds": 0,
        }

    output = output_path_for(source)
    original_size = source.stat().st_size
    expected = probe_duration(source) or float(fallback_duration or 0.0)
    tolerance = duration_tolerance(database)

    if output.is_file() and output.stat().st_size > 1024:
        existing_actual = probe_duration(output)
        same_as_published = existing_mp4 is not None and output.resolve() == existing_mp4.resolve()
        duration_ok = not expected or not existing_actual or existing_actual >= expected * tolerance
        if same_as_published or duration_ok:
            return {
                "status": "done",
                "path": output,
                "original_path": source,
                "size_bytes": output.stat().st_size,
                "original_size_bytes": original_size,
                "encoded_size_bytes": output.stat().st_size,
                "duration": existing_actual or expected or fallback_duration,
                "backend": "reused_mp4",
                "seconds": 0,
            }

    temporary = output.with_suffix(".encoding.mp4")
    temporary.unlink(missing_ok=True)
    available = shutil.disk_usage(source.parent).free
    estimated = int(original_size * 1.2)
    if available < estimated:
        raise RuntimeError(f"not enough free space: need ~{estimated} bytes, free {available}")

    started = time.monotonic()
    timeout = max(600, int(expected or fallback_duration or 0) * 30)
    try:
        backend_used = _run_with_fallback(
            recording_id,
            source,
            temporary,
            settings,
            timeout=timeout,
        )
    except Exception:
        temporary.unlink(missing_ok=True)
        raise

    actual = probe_duration(temporary)
    if expected and actual and actual < expected * tolerance:
        temporary.unlink(missing_ok=True)
        raise RuntimeError(f"encoded duration {actual:.0f}s is shorter than source {expected:.0f}s")

    encoded_size = temporary.stat().st_size
    if settings.get("skip_if_larger", True) and encoded_size >= original_size:
        temporary.unlink(missing_ok=True)
        remux_temp = output.with_suffix(".remuxing.mp4")
        remux_temp.unlink(missing_ok=True)
        adopted_remux = False
        try:
            _run_ffmpeg(
                remux_command(source, remux_temp),
                timeout=max(300, int(expected or 0) * 4),
                nice_value=_nice_from(settings),
            )
            remux_actual = probe_duration(remux_temp)
            remux_size = remux_temp.stat().st_size if remux_temp.is_file() else 0
            duration_ok = not (expected and remux_actual and remux_actual < expected * tolerance)
            if remux_size > 1024 and remux_size < original_size and duration_ok:
                remux_temp.replace(temporary)
                encoded_size = remux_size
                actual = remux_actual or actual
                backend_used = "remux_smaller"
                adopted_remux = True
        except Exception:
            logger.debug("smaller-remux fallback failed id=%s part=%s", recording_id, source, exc_info=True)
        finally:
            remux_temp.unlink(missing_ok=True)
        if not adopted_remux:
            elapsed = int(time.monotonic() - started)
            return {
                "status": "skipped",
                "reason": "encoded_larger_than_source",
                "path": source,
                "size_bytes": original_size,
                "original_size_bytes": original_size,
                "encoded_size_bytes": encoded_size,
                "duration": expected or fallback_duration,
                "backend": backend_used,
                "seconds": elapsed,
            }

    try:
        temporary.replace(output)
    except OSError:
        temporary.unlink(missing_ok=True)
        raise
    elapsed = int(time.monotonic() - started)
    return {
        "status": "done",
        "path": output,
        "original_path": source,
        "size_bytes": encoded_size,
        "original_size_bytes": original_size,
        "encoded_size_bytes": encoded_size,
        "duration": actual or expected or fallback_duration,
        "backend": backend_used,
        "seconds": elapsed,
    }


def _encode_multipart_recording(database, recording: dict, settings: dict) -> None:
    claim_id = recording.get("encode_claim_id")
    parts = [dict(part) for part in (recording.get("recording_parts") or [])]
    if not parts:
        _encode_recording(database, recording, settings)
        return

    current_main = str(recording.get("file_path") or "")
    existing_main = (
        Path(current_main)
        if current_main and Path(current_main).suffix.lower() in {".mp4", ".m4v"}
        else None
    )
    original_main = str(recording.get("original_file_path") or "")
    total_elapsed = 0
    last_backend_used = str(recording.get("encode_backend_used") or "")
    encoded_count = 0
    reused_count = 0
    skipped_count = 0

    modes = resolve_encode_modes(settings)
    logger.info(
        "multipart encoding started id=%s worker=%s parts=%s height=%s crf=%s mode=%s",
        recording["_id"],
        WORKER_ID,
        len(parts),
        settings.get("height"),
        settings.get("crf"),
        modes[0],
    )

    for index, part in enumerate(parts):
        raw_path = str(part.get("path") or "")
        if not raw_path:
            continue
        part_source = Path(raw_path)
        if part_source.suffix.lower() in {".mp4", ".m4v"}:
            if part_source.is_file():
                part["size_bytes"] = part_source.stat().st_size
            part.setdefault("encode_status", "done")
            continue
        if part.get("encode_status") == "skipped" and part_source.is_file():
            skipped_count += 1
            continue
        if not part_source.is_file():
            sibling = output_path_for(part_source)
            if sibling.is_file() and sibling.stat().st_size > 1024:
                part["original_path"] = str(part_source)
                part["path"] = str(sibling)
                part["size_bytes"] = sibling.stat().st_size
                part["encode_status"] = "done"
                part["original_retired"] = True
                reused_count += 1
                continue
            _fail(database, recording, claim_id, f"recording part file is missing: {part_source}")
            return

        try:
            with MediaReader(database, str(part_source)):
                result = _encode_part(
                    database,
                    recording["_id"],
                    part_source,
                    settings,
                    fallback_duration=float(part.get("duration") or 0),
                    existing_mp4=existing_main,
                )
        except Exception as exc:
            _fail(
                database,
                recording,
                claim_id,
                f"part {part.get('id', index)} encode failed: {exc}",
            )
            return

        if result["status"] == "done":
            part["original_path"] = str(part_source)
            part["path"] = str(result["path"])
            part["size_bytes"] = int(result["size_bytes"])
            part["original_size_bytes"] = int(result["original_size_bytes"])
            part["encode_status"] = "done"
            part["encode_backend_used"] = result["backend"]
            part["original_retired"] = False
            if result["backend"] == "reused_mp4":
                reused_count += 1
            else:
                encoded_count += 1
            total_elapsed += int(result.get("seconds") or 0)
            if result["backend"] != "reused_mp4" or not last_backend_used:
                last_backend_used = result["backend"]
        elif result["status"] == "skipped":
            part["encode_status"] = "skipped"
            part["encode_reason"] = result.get("reason") or "encoded_larger_than_source"
            part["size_bytes"] = int(result["size_bytes"])
            part["original_size_bytes"] = int(result["original_size_bytes"])
            part["encoded_size_bytes"] = int(result.get("encoded_size_bytes") or 0)
            skipped_count += 1
            total_elapsed += int(result.get("seconds") or 0)
            if not last_backend_used:
                last_backend_used = result["backend"]

        progress = database.recordings.update_one(
            {"_id": recording["_id"], "encode_claim_id": claim_id},
            {"$set": {"recording_parts": parts, "encode_heartbeat_at": datetime.now(UTC)}},
        )
        if progress.matched_count == 0:
            logger.warning("encode claim lost mid-multipart id=%s claim=%s", recording["_id"], claim_id)
            return

    final_file_path = ""
    for part in parts:
        if original_main and part.get("original_path") == original_main and part.get("path"):
            final_file_path = str(part["path"])
            break
        if current_main and part.get("path") == current_main:
            final_file_path = str(part["path"])
            break
    if not final_file_path:
        for part in reversed(parts):
            if part.get("path"):
                final_file_path = str(part["path"])
                break
    final_file_path = final_file_path or current_main

    total_size_bytes = sum(int(part.get("size_bytes") or 0) for part in parts)
    total_original_bytes = sum(
        int(part.get("original_size_bytes") or part.get("size_bytes") or 0) for part in parts
    )
    total_duration_sec = int(round(sum(float(part.get("duration") or 0) for part in parts)))
    all_skipped = bool(parts) and all(part.get("encode_status") == "skipped" for part in parts)
    keep_original = bool(settings.get("keep_original")) or all_skipped

    result = database.recordings.update_one(
        {"_id": recording["_id"], "encode_claim_id": claim_id},
        {
            "$set": {
                "recording_parts": parts,
                "file_path": final_file_path,
                "encode_status": "skipped" if all_skipped else "done",
                "encode_reason": "encoded_larger_than_source" if all_skipped else None,
                "encode_backend_used": last_backend_used or modes[0],
                "encoded_at": datetime.now(UTC),
                "encode_seconds": total_elapsed,
                "encoded_size_bytes": total_size_bytes,
                "original_size_bytes": total_original_bytes,
                "size_bytes": total_size_bytes,
                "duration_sec": total_duration_sec or recording.get("duration_sec"),
                "keep_original": keep_original,
                "original_retired": False,
                "encode_settings": {
                    "height": settings.get("height"),
                    "crf": settings.get("crf"),
                    "preset": settings.get("preset"),
                    "backend": settings.get("backend"),
                    "cpu_threads": _cpu_threads_from(settings),
                },
                "next_encode_attempt_at": None,
                "encode_error": None,
            }
        },
    )
    if result.matched_count == 0:
        logger.warning("encode claim lost id=%s claim=%s", recording["_id"], claim_id)
        return
    logger.info(
        "multipart encoding finished id=%s parts=%s encoded=%s reused=%s skipped=%s original_bytes=%s encoded_bytes=%s seconds=%s",
        recording["_id"],
        len(parts),
        encoded_count,
        reused_count,
        skipped_count,
        total_original_bytes,
        total_size_bytes,
        total_elapsed,
    )


def _run_with_fallback(
    recording_id,
    source: Path,
    temporary: Path,
    settings: dict,
    *,
    timeout: int,
) -> str:
    modes = resolve_encode_modes(settings)
    nice_value = _nice_from(settings)
    last_error: Exception | None = None
    for index, mode in enumerate(modes):
        temporary.unlink(missing_ok=True)
        command = encode_command(source, temporary, settings, mode=mode)
        try:
            _run_ffmpeg(command, timeout=timeout, nice_value=nice_value)
            return mode
        except Exception as exc:
            last_error = exc
            temporary.unlink(missing_ok=True)
            if index + 1 < len(modes):
                logger.warning(
                    "encoding mode=%s failed id=%s, falling back to mode=%s: %s",
                    mode,
                    recording_id,
                    modes[index + 1],
                    exc,
                )
    assert last_error is not None
    raise last_error


def _encode_recording(database, recording: dict, settings: dict) -> None:
    claim_id = recording.get("encode_claim_id")
    source = Path(recording["file_path"])
    if not source.is_file():
        _fail(database, recording, claim_id, "recording file is missing")
        return
    if source.suffix.lower() in {".mp4", ".m4v"}:
        database.recordings.update_one(
            {"_id": recording["_id"], "encode_claim_id": claim_id},
            {"$set": {"encode_status": "skipped", "encode_reason": "already_mp4"}},
        )
        return
    output = output_path_for(source)
    temporary = output.with_suffix(".encoding.mp4")
    temporary.unlink(missing_ok=True)
    available = shutil.disk_usage(source.parent).free
    estimated = int(source.stat().st_size * 1.2)
    if available < estimated:
        _fail(
            database,
            recording,
            claim_id,
            f"not enough free space: need ~{estimated} bytes, free {available}",
        )
        return
    modes = resolve_encode_modes(settings)
    logger.info(
        "encoding started id=%s worker=%s source=%s height=%s crf=%s mode=%s threads=%s",
        recording["_id"],
        WORKER_ID,
        source,
        settings.get("height"),
        settings.get("crf"),
        modes[0],
        _cpu_threads_from(settings),
    )
    # Historical rows stored the requested window in ``duration_sec``, which can
    # be far longer than the media if the upstream ended early. Validate against
    # the source file itself whenever it can be probed.
    expected = probe_duration(source)
    if not expected:
        expected = float(recording.get("duration_sec") or 0)
    started = time.monotonic()
    timeout = max(600, int(expected or recording.get("duration_sec") or 0) * 30)
    try:
        backend_used = _run_with_fallback(
            recording["_id"],
            source,
            temporary,
            settings,
            timeout=timeout,
        )
    except Exception as exc:
        temporary.unlink(missing_ok=True)
        _fail(database, recording, claim_id, f"encode failed: {exc}")
        return
    actual = probe_duration(temporary)
    # Re-encoding drops trailing partial frames, and the container duration is
    # rounded to whole seconds, so a healthy output can be a few percent short.
    # A truncated or failed transcode loses far more than this.
    tolerance = duration_tolerance(database)
    if expected and actual and actual < expected * tolerance:
        temporary.unlink(missing_ok=True)
        _fail(
            database,
            recording,
            claim_id,
            f"encoded duration {actual:.0f}s is shorter than source {expected:.0f}s",
        )
        return
    encoded_size = temporary.stat().st_size
    original_size = source.stat().st_size
    if settings.get("skip_if_larger", True) and encoded_size >= original_size:
        temporary.unlink(missing_ok=True)
        remux_temp = output.with_suffix(".remuxing.mp4")
        remux_temp.unlink(missing_ok=True)
        adopted_remux = False
        try:
            _run_ffmpeg(
                remux_command(source, remux_temp),
                timeout=max(300, int(expected or 0) * 4),
                nice_value=_nice_from(settings),
            )
            remux_actual = probe_duration(remux_temp)
            remux_size = remux_temp.stat().st_size if remux_temp.is_file() else 0
            duration_ok = not (expected and remux_actual and remux_actual < expected * tolerance)
            if remux_size > 1024 and remux_size < original_size and duration_ok:
                remux_temp.replace(temporary)
                encoded_size = remux_size
                actual = remux_actual or actual
                backend_used = "remux_smaller"
                adopted_remux = True
        except Exception:
            logger.debug("smaller-remux fallback failed id=%s", recording["_id"], exc_info=True)
        finally:
            remux_temp.unlink(missing_ok=True)
        if not adopted_remux:
            elapsed = int(time.monotonic() - started)
            database.recordings.update_one(
                {"_id": recording["_id"], "encode_claim_id": claim_id},
                {
                    "$set": {
                        "encode_status": "skipped",
                        "encode_reason": "encoded_larger_than_source",
                        "encode_backend_used": backend_used,
                        "encode_seconds": elapsed,
                        "original_size_bytes": original_size,
                        "encoded_size_bytes": encoded_size,
                        "keep_original": True,
                        "next_encode_attempt_at": None,
                        "encode_error": None,
                    }
                },
            )
            logger.info(
                "encoding skipped (larger than source) id=%s backend=%s original_bytes=%s encoded_bytes=%s seconds=%s",
                recording["_id"],
                backend_used,
                original_size,
                encoded_size,
                elapsed,
            )
            return
    try:
        temporary.replace(output)
    except OSError as exc:
        temporary.unlink(missing_ok=True)
        _fail(database, recording, claim_id, f"could not publish encoded file: {exc}")
        return
    elapsed = int(time.monotonic() - started)
    result = database.recordings.update_one(
        {"_id": recording["_id"], "encode_claim_id": claim_id},
        {
            "$set": {
                "file_path": str(output),
                "encode_status": "done",
                "encode_backend_used": backend_used,
                "encoded_at": datetime.now(UTC),
                "encode_seconds": elapsed,
                "encoded_size_bytes": encoded_size,
                "original_size_bytes": original_size,
                "size_bytes": encoded_size,
                "duration_sec": int(round(actual)) if actual else recording.get("duration_sec"),
                "encode_settings": {
                    "height": settings.get("height"),
                    "crf": settings.get("crf"),
                    "preset": settings.get("preset"),
                    "backend": settings.get("backend"),
                    "cpu_threads": _cpu_threads_from(settings),
                },
                "next_encode_attempt_at": None,
                "encode_error": None,
            }
        },
    )
    if result.matched_count == 0:
        output.unlink(missing_ok=True)
        logger.warning("encode claim lost id=%s claim=%s", recording["_id"], claim_id)
        return
    # Deferred retirement is guarded by reader leases and ASR's terminal state.
    logger.info(
        "encoding finished id=%s backend=%s original_bytes=%s encoded_bytes=%s seconds=%s",
        recording["_id"],
        backend_used,
        original_size,
        encoded_size,
        elapsed,
    )


def requeue_pending(database) -> int:
    """Mark recordings the encoder has not seen yet.

    Covers rows created before rc.6 (no ``encode_status``), rows recorded while
    compression was disabled, and historical multi-part recordings that still
    carry unencoded ``.ts`` parts.  Rows already marked ``done``/``skipped``
    with no remaining unencoded parts are left alone so a restart never
    re-encodes the archive.
    """
    terminal_statuses = [
        "completed",
        "asr_processing",
        "asr_done",
        "summarizing",
        "summarized",
        "asr_failed",
        "summary_failed",
    ]
    missing_status = database.recordings.update_many(
        {
            "encode_status": {"$exists": False},
            "file_path": {"$exists": True},
            "status": {"$in": terminal_statuses},
        },
        {"$set": {"encode_status": "pending"}},
    )
    multipart_unencoded = database.recordings.update_many(
        {
            "encode_status": "done",
            "status": {"$in": terminal_statuses},
            "recording_parts": {
                "$elemMatch": {
                    "path": {"$regex": r"\.ts$", "$options": "i"},
                    "encode_status": {"$ne": "skipped"},
                }
            },
        },
        {"$set": {"encode_status": "pending", "next_encode_attempt_at": None}},
    )
    return missing_status.modified_count + multipart_unencoded.modified_count


def _temporary_encode_paths(recording: dict) -> list[Path]:
    paths: list[Path] = []
    raw_main = recording.get("file_path")
    if raw_main:
        paths.append(Path(raw_main).with_suffix(".encoding.mp4"))
    for part in recording.get("recording_parts") or []:
        raw_part = part.get("path")
        if raw_part:
            candidate = Path(raw_part).with_suffix(".encoding.mp4")
            if candidate not in paths:
                paths.append(candidate)
    return paths


def reclaim_orphans(database, apply: bool = True) -> int:
    """Requeue claims whose worker is gone and drop its temporary file.

    A transcode can outlive its worker when the container is recreated during
    an upgrade. The lease alone would eventually expire, but the orphaned
    ``.encoding.mp4`` would keep its disk space until then. A claim is treated
    as orphaned once its heartbeat is older than one heartbeat interval -
    workers refresh it every few seconds.
    """
    cutoff = datetime.now(UTC) - timedelta(seconds=encode_heartbeat_seconds() * 3)
    reclaimed = 0
    for recording in database.recordings.find(
        {"encode_status": "encoding", "encode_heartbeat_at": {"$lt": cutoff}}
    ):
        temporaries = _temporary_encode_paths(recording)
        logger.warning(
            "reclaiming orphaned encode id=%s worker=%s temporary=%s",
            recording["_id"],
            recording.get("encode_worker"),
            temporaries[0] if temporaries else "",
        )
        if apply:
            for temporary in temporaries:
                temporary.unlink(missing_ok=True)
            database.recordings.update_one(
                {"_id": recording["_id"], "encode_status": "encoding"},
                {
                    "$set": {"encode_status": "pending", "next_encode_attempt_at": None},
                    "$unset": {"encode_claim_id": "", "encode_worker": ""},
                },
            )
        reclaimed += 1
    return reclaimed


def duration_tolerance(database=None) -> float:
    """Fraction of the source duration a valid transcode must retain."""
    return float(load_recording_runtime(database)["encode_min_duration_ratio"])


def encode_heartbeat_seconds() -> int:
    return _env_int("RECORDING_ENCODE_HEARTBEAT_SECONDS", 30, 5)


def heartbeat_loop(database, stop: threading.Event) -> None:
    """Keep ``encode_heartbeat_at`` fresh for every claim of this worker."""
    interval = encode_heartbeat_seconds()
    while not stop.wait(interval):
        try:
            database.recordings.update_many(
                {"encode_status": "encoding", "encode_worker": WORKER_ID},
                {"$set": {"encode_heartbeat_at": datetime.now(UTC)}},
            )
            for recording in database.recordings.find(
                {"encode_status": "encoding", "encode_worker": WORKER_ID}
            ):
                mtimes = [
                    temp.stat().st_mtime
                    for temp in _temporary_encode_paths(recording)
                    if temp.is_file()
                ]
                if mtimes:
                    database.recordings.update_one(
                        {"_id": recording["_id"], "encode_claim_id": recording["encode_claim_id"]},
                        {"$set": {"encode_progress_at": datetime.fromtimestamp(max(mtimes), UTC)}},
                    )
        except Exception:
            logger.warning("encode heartbeat failed", exc_info=True)


def run_once(database, *, now: datetime | None = None) -> bool:
    reap_originals(database)
    settings = load_settings(database)
    if not settings.get("enabled"):
        return False
    if not in_encode_window(settings, now=now):
        return False
    job = claim_job(database)
    if not job:
        return False
    encode_recording(database, job, settings)
    return True


def main() -> None:
    configure_logging()
    database = connect_database()
    concurrency = encode_concurrency(database)
    startup_settings = load_settings(database)
    modes = resolve_encode_modes(startup_settings)
    logger.info(
        "encoder starting worker=%s concurrency=%s backend=%s resolved_modes=%s schedule=%s",
        WORKER_ID,
        concurrency,
        startup_settings.get("backend"),
        modes,
        encode_window_label(startup_settings) if startup_settings.get("schedule_enabled") else "always",
    )
    if load_recording_runtime(database)["encode_backlog"]:
        queued = requeue_pending(database)
        if queued:
            logger.info("encoder queued recordings count=%s", queued)
    reclaimed = reclaim_orphans(database)
    if reclaimed:
        logger.info("encoder reclaimed orphaned jobs count=%s", reclaimed)
    stop = threading.Event()
    heartbeat = threading.Thread(target=heartbeat_loop, args=(database, stop), daemon=True)
    heartbeat.start()
    lifecycle = threading.Thread(
        target=media_lifecycle_loop, args=(database, stop), name="media-lifecycle", daemon=True
    )
    lifecycle.start()
    deferred_logged = False
    with ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="encode") as pool:
        futures = set()
        while not stop.is_set():
            try:
                reap_originals(database)
                futures = {future for future in futures if not future.done()}
                settings = load_settings(database)
                if not settings.get("enabled"):
                    deferred_logged = False
                    stop.wait(encode_poll_seconds(database))
                    continue
                if not in_encode_window(settings):
                    if not deferred_logged:
                        logger.info(
                            "encoder outside scheduled window (%s); deferring new jobs",
                            encode_window_label(settings),
                        )
                        deferred_logged = True
                    stop.wait(encode_poll_seconds(database))
                    continue
                if deferred_logged:
                    logger.info(
                        "encoder entered scheduled window (%s); resuming job claims",
                        encode_window_label(settings),
                    )
                    deferred_logged = False
                while len(futures) < concurrency:
                    job = claim_job(database)
                    if not job:
                        break
                    futures.add(pool.submit(encode_recording, database, job, settings))
            except Exception:
                logger.exception("encoder iteration failed")
            stop.wait(encode_poll_seconds(database))


if __name__ == "__main__":
    main()
