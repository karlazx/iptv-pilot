"""Transcode completed recordings to a smaller browser-playable MP4.

The recorder captures MPEG-TS and this worker can publish H.264/AAC MP4 while
ASR continues reading its immutable source. Original retirement waits for ASR
to finish and for cross-process reader leases to drain.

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
from iptv_pilot.recorder.encoding import load_settings
from iptv_pilot.settings import load_recording_runtime

logger = logging.getLogger(__name__)
WORKER_ID = f"{socket.gethostname()}:{os.getpid()}"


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
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def encode_command(source: Path, output: Path, settings: dict) -> list[str]:
    """Build the ffmpeg command for a capped-resolution MP4 rewrite.

    Audio is always re-encoded to AAC: IPTV transport streams commonly carry
    MP2 audio, which cannot be muxed into MP4.
    """
    command = [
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
    ]
    height = int(settings.get("height") or 0)
    if height > 0:
        # -2 keeps the width even (required by yuv420p). `min(...,ih)` caps the
        # height without upscaling SD channels, which would only cost bitrate.
        # The comma is escaped because ffmpeg parses the filtergraph itself.
        command += ["-vf", f"scale=-2:min({height}\\,ih)"]
    command += [
        "-c:v",
        "libx264",
        "-preset",
        settings.get("preset") or "veryfast",
        "-crf",
        str(int(settings.get("crf") or 26)),
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        # IPTV transport streams often interleave badly damaged packets; ffmpeg
        # aborts with "Too many packets buffered for output stream" unless the
        # muxing queue is allowed to grow. 64 packets is ffmpeg's own default
        # recommendation for remuxing variable streams.
        "-max_muxing_queue_size",
        "4096",
        "-movflags",
        "+faststart",
        "-f",
        "mp4",
        str(output),
    ]
    return command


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
    source = recording["file_path"]
    if Path(source).suffix.lower() not in {".mp4", ".m4v"}:
        database.recordings.update_one({"_id": recording["_id"], "encode_claim_id": recording.get("encode_claim_id")},
            [{"$set": {"asr_source_path": {"$ifNull": ["$asr_source_path", source]},
                       "original_file_path": {"$ifNull": ["$original_file_path", source]},
                       "keep_original": bool(settings.get("keep_original") or recording.get("recording_parts"))}}])
    with MediaReader(database, source):
        _encode_recording(database, recording, settings)
    reap_originals(database)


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
    logger.info(
        "encoding started id=%s worker=%s source=%s height=%s crf=%s",
        recording["_id"],
        WORKER_ID,
        source,
        settings.get("height"),
        settings.get("crf"),
    )
    # Historical rows stored the requested window in ``duration_sec``, which can
    # be far longer than the media if the upstream ended early. Validate against
    # the source file itself whenever it can be probed.
    expected = probe_duration(source)
    if not expected:
        expected = float(recording.get("duration_sec") or 0)
    started = time.monotonic()
    try:
        subprocess.run(
            encode_command(source, temporary, settings),
            check=True,
            timeout=max(600, int(expected or recording.get("duration_sec") or 0) * 30),
            env=ffmpeg_environment(_ffmpeg_executable()),
        )
    except Exception as exc:
        temporary.unlink(missing_ok=True)
        _fail(database, recording, claim_id, f"encode failed: {exc}")
        return
    actual = probe_duration(temporary)
    # Re-encoding drops trailing partial frames, and the container duration is
    # rounded to whole seconds, so a healthy output can be a few percent short.
    # A truncated or failed transcode loses far more than this.
    if expected and actual and actual < expected * duration_tolerance(database):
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
    try:
        temporary.replace(output)
    except OSError as exc:
        temporary.unlink(missing_ok=True)
        _fail(database, recording, claim_id, f"could not publish encoded file: {exc}")
        return
    result = database.recordings.update_one(
        {"_id": recording["_id"], "encode_claim_id": claim_id},
        {
            "$set": {
                "file_path": str(output),
                "encode_status": "done",
                "encoded_at": datetime.now(UTC),
                "encode_seconds": int(time.monotonic() - started),
                "encoded_size_bytes": encoded_size,
                "original_size_bytes": original_size,
                "size_bytes": encoded_size,
                "duration_sec": int(round(actual)) if actual else recording.get("duration_sec"),
                "encode_settings": {
                    "height": settings.get("height"),
                    "crf": settings.get("crf"),
                    "preset": settings.get("preset"),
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
        "encoding finished id=%s original_bytes=%s encoded_bytes=%s seconds=%s",
        recording["_id"],
        original_size,
        encoded_size,
        int(time.monotonic() - started),
    )


def requeue_pending(database) -> int:
    """Mark recordings the encoder has not seen yet.

    Covers rows created before rc.6 (no ``encode_status``) and rows recorded
    while compression was disabled.  Rows already marked ``done``/``skipped``
    are left alone so a restart never re-encodes the archive.
    """
    result = database.recordings.update_many(
        {
            "encode_status": {"$exists": False},
            "file_path": {"$exists": True},
            "status": {"$in": ["completed", "asr_processing", "asr_done", "summarizing", "summarized", "asr_failed", "summary_failed"]},
        },
        {"$set": {"encode_status": "pending"}},
    )
    return result.modified_count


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
        source = Path(recording.get("file_path") or "")
        temporary = source.with_suffix(".encoding.mp4")
        logger.warning(
            "reclaiming orphaned encode id=%s worker=%s temporary=%s",
            recording["_id"],
            recording.get("encode_worker"),
            temporary,
        )
        if apply:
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
                temporary = Path(recording["file_path"]).with_suffix(".encoding.mp4")
                if temporary.is_file():
                    database.recordings.update_one(
                        {"_id": recording["_id"], "encode_claim_id": recording["encode_claim_id"]},
                        {"$set": {"encode_progress_at": datetime.fromtimestamp(temporary.stat().st_mtime, UTC)}},
                    )
        except Exception:
            logger.warning("encode heartbeat failed", exc_info=True)


def run_once(database) -> bool:
    reap_originals(database)
    settings = load_settings(database)
    if not settings.get("enabled"):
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
    logger.info("encoder starting worker=%s concurrency=%s", WORKER_ID, concurrency)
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
    with ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="encode") as pool:
        futures = set()
        while not stop.is_set():
            try:
                reap_originals(database)
                futures = {future for future in futures if not future.done()}
                settings = load_settings(database)
                if not settings.get("enabled"):
                    stop.wait(encode_poll_seconds(database))
                    continue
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
