"""Lightweight on-demand HLS VOD segmenter for unencoded MPEG-TS recordings.

Unencoded ``.ts`` captures cannot be played natively by browser ``<video>``
elements.  Instead of blocking until a full multi-gigabyte ``.ts`` file is
remuxed into a single ``+faststart`` MP4, this module runs ``ffmpeg`` in the
background with ``-hls_playlist_type event`` so ``hls.js`` can start streaming
within 1–3 seconds while the remaining segments are written to cache.

Audio is copied untouched (``-c copy``) whenever the input already carries AAC;
otherwise video is copied untouched and only audio is transcoded to AAC.
"""

from __future__ import annotations

import atexit
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from iptv_pilot.common.ffmpeg import ffmpeg_environment
from iptv_pilot.common.media_refs import MediaReader
from iptv_pilot.web.media import (
    MediaNotFoundError,
    MediaPathError,
    MediaPreparationError,
    prune_media_cache,
    resolve_recording_file,
)

logger = logging.getLogger(__name__)

TS_SUFFIXES = {".ts", ".m2ts", ".mts"}
SEGMENT_NAME_RE = re.compile(r"^seg_\d{5}\.ts$")
_SAFE_ID_RE = re.compile(r"[^A-Za-z0-9_-]+")
_AUDIO_CODEC_RE = re.compile(r"Stream #\d+:\d+.*Audio:\s*([A-Za-z0-9_]+)")

DEFAULT_SEGMENT_SECONDS = 4
DEFAULT_FIRST_SEGMENT_TIMEOUT = 15.0
DEFAULT_MAX_CONCURRENT_JOBS = 2


def is_ts_media(path: str | Path | None) -> bool:
    if not path:
        return False
    return Path(path).suffix.lower() in TS_SUFFIXES


def _ffmpeg_executable() -> str:
    configured = os.getenv("FFMPEG_BIN", "auto").strip()
    if configured not in {"", "auto"}:
        return configured
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:  # pragma: no cover - depends on deployment image
        raise MediaPreparationError("ffmpeg runtime is unavailable") from exc


def hls_cache_key(recording_id: str, source: Path) -> str:
    stat = source.stat()
    safe_id = _SAFE_ID_RE.sub("-", str(recording_id)).strip("-") or "recording"
    return f"{safe_id}-{stat.st_size}-{stat.st_mtime_ns}"


def probe_audio_codec(executable: str, source: Path) -> str | None:
    """Return the first audio stream codec name in lowercase, or None."""
    try:
        completed = subprocess.run(
            [executable, "-hide_banner", "-nostdin", "-i", str(source)],
            capture_output=True,
            text=True,
            timeout=10,
            env=ffmpeg_environment(executable),
        )
    except Exception:
        return None
    match = _AUDIO_CODEC_RE.search(completed.stderr or "")
    return match.group(1).lower() if match else None


def hls_vod_command(
    executable: str,
    source: Path,
    job_dir: Path,
    *,
    copy_audio: bool,
    segment_seconds: int = DEFAULT_SEGMENT_SECONDS,
) -> list[str]:
    codec_args = ["-c", "copy"] if copy_audio else ["-c:v", "copy", "-c:a", "aac", "-b:a", "128k"]
    return [
        executable,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(source),
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        *codec_args,
        "-f",
        "hls",
        "-hls_time",
        str(max(2, int(segment_seconds))),
        "-hls_list_size",
        "0",
        "-hls_playlist_type",
        "event",
        "-hls_flags",
        "independent_segments+temp_file",
        "-hls_segment_filename",
        str(job_dir / "seg_%05d.ts"),
        str(job_dir / "index.m3u8"),
    ]


def _manifest_has_ready_segment(manifest: Path) -> bool:
    if not manifest.is_file():
        return False
    try:
        text = manifest.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False
    if "#EXTINF:" not in text:
        return False
    for line in text.splitlines():
        name = line.strip()
        if SEGMENT_NAME_RE.match(name):
            seg = manifest.parent / name
            if seg.is_file() and seg.stat().st_size > 1024:
                return True
    return False


def _clear_partial_artifacts(job_dir: Path) -> None:
    if not job_dir.is_dir():
        return
    for item in job_dir.iterdir():
        try:
            if item.is_file():
                item.unlink(missing_ok=True)
        except OSError:
            pass


@dataclass
class _VodJob:
    key: str
    job_dir: Path
    finished: bool = False
    error: str | None = None
    proc: subprocess.Popen | None = field(default=None, repr=False)


class HlsVodManager:
    """Manages bounded background HLS VOD slicing jobs for unencoded TS files."""

    def __init__(self, *, max_concurrent: int = DEFAULT_MAX_CONCURRENT_JOBS) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, _VodJob] = {}
        self._semaphore = threading.Semaphore(max(1, int(max_concurrent)))

    def active_keys(self) -> set[str]:
        with self._lock:
            return {key for key, job in self._jobs.items() if not job.finished}

    def _run_ffmpeg_once(
        self,
        job: _VodJob,
        command: list[str],
        *,
        timeout_seconds: int,
    ) -> tuple[bool, str]:
        try:
            proc = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                env=ffmpeg_environment(command[0]),
            )
        except Exception as exc:
            return False, str(exc)
        with self._lock:
            job.proc = proc
        try:
            _, stderr = proc.communicate(timeout=max(60, int(timeout_seconds)))
            return proc.returncode == 0, (stderr or "").strip()
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            return False, "HLS slicing timed out"
        finally:
            with self._lock:
                if job.proc is proc:
                    job.proc = None

    def _worker(
        self,
        job: _VodJob,
        database,
        safe_id_prefix: str,
        source: Path,
        cache_dir: Path,
        maximum_cache_bytes: int,
        timeout_seconds: int,
    ) -> None:
        vod_root = cache_dir / "hls-vod"
        manifest = job.job_dir / "index.m3u8"
        done_marker = job.job_dir / ".done"
        fail_marker = job.job_dir / ".failed"
        reader = MediaReader(database, source) if database is not None else None
        try:
            if reader is not None:
                reader.__enter__()
            with self._semaphore:
                executable = _ffmpeg_executable()
                audio_codec = probe_audio_codec(executable, source)
                prefer_copy = audio_codec in {None, "aac"}
                ok, err = self._run_ffmpeg_once(
                    job,
                    hls_vod_command(executable, source, job.job_dir, copy_audio=prefer_copy),
                    timeout_seconds=timeout_seconds,
                )
                if not ok and prefer_copy:
                    logger.info(
                        "hls-vod copy mode failed key=%s, retrying with AAC audio transcode: %s",
                        job.key,
                        err[-300:],
                    )
                    _clear_partial_artifacts(job.job_dir)
                    ok, err = self._run_ffmpeg_once(
                        job,
                        hls_vod_command(executable, source, job.job_dir, copy_audio=False),
                        timeout_seconds=timeout_seconds,
                    )
                if not ok or not manifest.is_file():
                    detail = err[-500:] if err else "recording could not be segmented for HLS playback"
                    job.error = detail
                    try:
                        fail_marker.write_text(detail, encoding="utf-8")
                    except OSError:
                        pass
                    return
                fail_marker.unlink(missing_ok=True)
                done_marker.write_text("ok\n", encoding="utf-8")
                # Remove older cached HLS directories for the same recording id.
                for stale in vod_root.glob(f"{safe_id_prefix}-*"):
                    if stale != job.job_dir and stale.is_dir() and stale.name not in self.active_keys():
                        shutil.rmtree(stale, ignore_errors=True)
                prune_media_cache(
                    cache_dir,
                    maximum_cache_bytes,
                    keep=job.job_dir,
                    active_vod_keys=self.active_keys(),
                )
        except Exception as exc:
            job.error = str(exc)
            logger.warning("hls-vod worker failed key=%s", job.key, exc_info=True)
        finally:
            if reader is not None:
                try:
                    reader.close()
                except Exception:
                    pass
            with self._lock:
                job.finished = True

    def ensure_manifest(
        self,
        database,
        recording_id: str,
        recording: dict,
        recordings_root: Path,
        cache_dir: Path,
        *,
        maximum_cache_bytes: int = 20 * 1024**3,
        timeout_seconds: int = 300,
        first_segment_timeout: float = DEFAULT_FIRST_SEGMENT_TIMEOUT,
    ) -> tuple[Path, bool]:
        """Ensure an HLS VOD manifest is ready to stream; return ``(path, is_complete)``."""
        source = resolve_recording_file(recording, recordings_root)
        if not is_ts_media(source):
            raise MediaPreparationError("HLS VOD is only used for MPEG-TS recordings")

        vod_root = cache_dir / "hls-vod"
        vod_root.mkdir(parents=True, exist_ok=True)
        key = hls_cache_key(recording_id, source)
        safe_id_prefix = _SAFE_ID_RE.sub("-", str(recording_id)).strip("-") or "recording"
        job_dir = vod_root / key
        manifest = job_dir / "index.m3u8"
        done_marker = job_dir / ".done"

        if done_marker.is_file() and manifest.is_file():
            try:
                job_dir.touch()
                done_marker.touch()
            except OSError:
                pass
            return manifest, True

        with self._lock:
            job = self._jobs.get(key)
            if job is None or job.finished:
                if done_marker.is_file() and manifest.is_file():
                    return manifest, True
                job_dir.mkdir(parents=True, exist_ok=True)
                _clear_partial_artifacts(job_dir)
                job = _VodJob(key=key, job_dir=job_dir)
                self._jobs[key] = job
                thread = threading.Thread(
                    target=self._worker,
                    args=(job, database, safe_id_prefix, source, cache_dir, maximum_cache_bytes, timeout_seconds),
                    daemon=True,
                    name=f"hls-vod-{safe_id_prefix[:16]}",
                )
                thread.start()

        deadline = time.monotonic() + max(2.0, float(first_segment_timeout))
        while time.monotonic() < deadline:
            if done_marker.is_file() and manifest.is_file():
                return manifest, True
            if _manifest_has_ready_segment(manifest):
                return manifest, False
            if job.finished:
                if done_marker.is_file() and manifest.is_file():
                    return manifest, True
                raise MediaPreparationError(job.error or "HLS VOD preparation failed")
            time.sleep(0.15)

        if manifest.is_file() and _manifest_has_ready_segment(manifest):
            return manifest, done_marker.is_file()
        raise MediaPreparationError("HLS streaming preparation timed out waiting for first segment")

    def resolve_segment(
        self,
        recording_id: str,
        recording: dict,
        recordings_root: Path,
        cache_dir: Path,
        segment_name: str,
    ) -> Path:
        if not SEGMENT_NAME_RE.match(segment_name):
            raise MediaPathError("invalid HLS segment name")
        source = resolve_recording_file(recording, recordings_root)
        key = hls_cache_key(recording_id, source)
        job_dir = (cache_dir / "hls-vod" / key).resolve()
        seg_path = (job_dir / segment_name).resolve()
        if not seg_path.is_relative_to(job_dir) or not seg_path.is_file():
            raise MediaNotFoundError("HLS segment not found")
        try:
            job_dir.touch()
        except OSError:
            pass
        return seg_path

    def shutdown(self) -> None:
        with self._lock:
            procs = [job.proc for job in self._jobs.values() if job.proc is not None]
        for proc in procs:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass


hls_vod_manager = HlsVodManager()
atexit.register(hls_vod_manager.shutdown)
