from __future__ import annotations

import json
import logging
import queue
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np

PTS_RE = re.compile("pts_time:\\s*(-?\\d+(?:\\.\\d+)?)")
logger = logging.getLogger(__name__)


class PermanentMediaError(RuntimeError):
    pass


@dataclass(frozen=True)
class VideoMeta:
    width: int
    height: int
    duration: float
    codec_name: str


@dataclass(frozen=True)
class RoiLayout:
    src_width: int
    src_height: int
    top_y: int
    top_h: int
    bot_y: int
    bot_h: int
    out_width: int
    out_height: int
    top_out_height: int
    filtergraph: str


@dataclass
class ExtractedFrame:
    pts: float
    image: np.ndarray


def resolve_ffmpeg_binaries() -> tuple[str, str]:
    ffmpeg_bin = shutil.which("ffmpeg") or ""
    if not ffmpeg_bin:
        from imageio_ffmpeg import get_ffmpeg_exe

        ffmpeg_bin = get_ffmpeg_exe()
    ffprobe_bin = shutil.which("ffprobe") or ""
    if not ffprobe_bin:
        candidate = Path(ffmpeg_bin).with_name("ffprobe" + Path(ffmpeg_bin).suffix)
        if candidate.exists():
            ffprobe_bin = str(candidate)
    return (ffmpeg_bin, ffprobe_bin)


INPUT_OPTIONS = [
    "-protocol_whitelist",
    "file",
    "-format_whitelist",
    "mov,matroska,mpegts,avi,mpeg",
]


def local_media(path: str | Path) -> Path:
    media = Path(path)
    if str(media).startswith(("\\\\", "//")):
        raise ValueError("missing local media")
    media = media.resolve()
    if str(media).startswith(("\\\\", "//")) or not media.is_file():
        raise ValueError("missing local media")
    return media


def probe_video(
    path: str | Path, *, ffprobe_bin: str | None = None, ffmpeg_bin: str | None = None
) -> VideoMeta:
    media = local_media(path)
    if media.stat().st_size <= 0:
        raise PermanentMediaError("media file missing or empty")
    if ffprobe_bin is None and not ffmpeg_bin:
        ffmpeg_bin, ffprobe_bin = resolve_ffmpeg_binaries()
    probe = ffprobe_bin
    if probe:
        cmd = [
            probe,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height,codec_name:format=duration",
            "-of",
            "json",
            *INPUT_OPTIONS,
            str(media),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
        if res.returncode != 0:
            raise PermanentMediaError(f"ffprobe failed rc={res.returncode}")
        try:
            payload = json.loads(res.stdout or "{}")
        except json.JSONDecodeError as exc:
            raise PermanentMediaError("ffprobe returned invalid json") from exc
        streams = payload.get("streams") or []
        if not streams:
            raise PermanentMediaError("no video stream found")
        stream = streams[0]
        width = int(stream.get("width") or 0)
        height = int(stream.get("height") or 0)
        if width <= 0 or height <= 0:
            raise PermanentMediaError("invalid video dimensions")
        raw_dur = (payload.get("format") or {}).get("duration") or stream.get("duration") or 0.0
        try:
            duration = max(0.0, float(raw_dur))
        except (TypeError, ValueError):
            duration = 0.0
        return VideoMeta(
            width=width,
            height=height,
            duration=duration,
            codec_name=str(stream.get("codec_name") or "unknown"),
        )
    ff = ffmpeg_bin or resolve_ffmpeg_binaries()[0]
    res = subprocess.run(
        [ff, "-hide_banner", *INPUT_OPTIONS, "-i", str(media)],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=30,
        check=False,
    )
    stderr = res.stderr or ""
    dim = re.search("Video:\\s*([a-zA-Z0-9_]+).*?,\\s*(\\d{2,5})x(\\d{2,5})", stderr)
    if not dim:
        raise PermanentMediaError("unable to determine video stream dimensions")
    dur_match = re.search("Duration:\\s*(\\d+):(\\d+):(\\d+(?:\\.\\d+)?)", stderr)
    duration = 0.0
    if dur_match:
        duration = (
            int(dur_match.group(1)) * 3600
            + int(dur_match.group(2)) * 60
            + float(dur_match.group(3))
        )
    return VideoMeta(
        width=int(dim.group(2)),
        height=int(dim.group(3)),
        duration=duration,
        codec_name=dim.group(1).lower(),
    )


def _even(value: int, minimum: int = 2) -> int:
    val = max(minimum, int(value))
    return val if val % 2 == 0 else val - 1


def compute_roi_layout(
    width: int, height: int, roi: tuple[float, float, float, float], *, max_width: int = 1280
) -> RoiLayout:
    t0, t1, b0, b1 = roi
    top_y = _even(int(height * t0), minimum=0)
    top_h = _even(int(height * max(0.0, t1 - t0)), minimum=0) if t1 > t0 else 0
    if top_y + top_h > height:
        top_h = _even(height - top_y, minimum=0)
    bot_y = _even(int(height * b0), minimum=0)
    bot_h = _even(int(height * max(0.0, b1 - b0)), minimum=0) if b1 > b0 else 0
    if bot_y + bot_h > height:
        bot_h = _even(height - bot_y, minimum=0)
    if top_h <= 0 and bot_h <= 0:
        raise ValueError("ROI top and bottom heights cannot both be zero")
    out_w = _even(min(width, max_width), minimum=64)
    scale_ratio = out_w / float(width)
    top_out_h = _even(round(top_h * scale_ratio), minimum=2) if top_h > 0 else 0
    bot_out_h = _even(round(bot_h * scale_ratio), minimum=2) if bot_h > 0 else 0
    out_h = top_out_h + bot_out_h
    if top_h > 0 and bot_h > 0:
        vf = f"split[t][b];[t]crop={width}:{top_h}:0:{top_y},scale={out_w}:{top_out_h}[top];[b]crop={width}:{bot_h}:0:{bot_y},scale={out_w}:{bot_out_h}[bot];[top][bot]vstack,showinfo"
    elif top_h > 0:
        vf = f"crop={width}:{top_h}:0:{top_y},scale={out_w}:{top_out_h},showinfo"
    else:
        vf = f"crop={width}:{bot_h}:0:{bot_y},scale={out_w}:{bot_out_h},showinfo"
    return RoiLayout(
        src_width=width,
        src_height=height,
        top_y=top_y,
        top_h=top_h,
        bot_y=bot_y,
        bot_h=bot_h,
        out_width=out_w,
        out_height=out_h,
        top_out_height=top_out_h,
        filtergraph=vf,
    )


def compute_uniform_stride(duration: float, min_interval_seconds: float, max_frames: int) -> float:
    base = max(0.5, float(min_interval_seconds))
    if duration <= 0 or max_frames <= 0:
        return base
    return max(base, float(duration) / float(max_frames))


def edge_mask(bgr_frame: np.ndarray) -> np.ndarray:
    import numpy as np

    if bgr_frame.ndim != 3 or bgr_frame.shape[2] < 3:
        raise ValueError("expected HxWx3 BGR frame")
    h, w, _ = bgr_frame.shape
    step_y = max(1, h // 64)
    step_x = max(1, w // 160)
    small = bgr_frame[::step_y, ::step_x, :]
    gray = (0.114 * small[:, :, 0] + 0.587 * small[:, :, 1] + 0.299 * small[:, :, 2]).astype(
        np.float32
    )
    gx = np.abs(np.diff(gray, axis=1, prepend=gray[:, :1]))
    gy = np.abs(np.diff(gray, axis=0, prepend=gray[:1, :]))
    grad = gx + gy
    threshold = max(28.0, float(np.percentile(grad, 82)))
    return (grad >= threshold).astype(np.uint8)


def frame_diff(mask_a: np.ndarray, mask_b: np.ndarray) -> float:
    import numpy as np

    if mask_a.shape != mask_b.shape:
        return 1.0
    union = int(np.count_nonzero(mask_a | mask_b))
    if union == 0:
        return 0.0
    changed = int(np.count_nonzero(mask_a ^ mask_b))
    return float(changed) / float(union)


def _read_exact(stream, size: int) -> bytes | None:
    chunks = []
    remaining = size
    while remaining > 0:
        chunk = stream.read(remaining)
        if not chunk:
            return None if not chunks else b"".join(chunks)
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def iter_keyframe_strips(
    path: str | Path,
    layout: RoiLayout,
    *,
    min_interval_seconds: float = 3.5,
    max_frames: int = 300,
    duration: float = 0.0,
    ffmpeg_threads: int = 2,
    ffmpeg_bin: str | None = None,
    stats_out: dict | None = None,
) -> Iterator[ExtractedFrame]:
    import numpy as np

    ff = ffmpeg_bin or resolve_ffmpeg_binaries()[0]
    stride = compute_uniform_stride(duration, min_interval_seconds, max_frames)
    frame_bytes = layout.out_width * layout.out_height * 3
    cmd = [
        ff,
        "-nostdin",
        "-hide_banner",
        "-skip_frame",
        "nokey",
        "-threads",
        str(max(1, int(ffmpeg_threads))),
        "-filter_threads",
        "1",
        *INPUT_OPTIONS,
        "-i",
        str(local_media(path)),
        "-map",
        "0:v:0",
        "-an",
        "-sn",
        "-dn",
        "-vf",
        layout.filtergraph,
        "-vsync",
        "0",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-",
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    pts_queue: queue.Queue[float | None] = queue.Queue()
    stderr_tail: list[str] = []

    def _consume_stderr() -> None:
        assert proc.stderr is not None
        try:
            for raw_line in proc.stderr:
                line = raw_line.decode("utf-8", errors="ignore").strip()
                m = PTS_RE.search(line)
                if m:
                    try:
                        pts_queue.put(max(0.0, float(m.group(1))))
                    except ValueError:
                        pts_queue.put(0.0)
                elif line:
                    stderr_tail.append(line)
                    if len(stderr_tail) > 20:
                        stderr_tail.pop(0)
        finally:
            pts_queue.put(None)

    reader_thread = threading.Thread(target=_consume_stderr, daemon=True)
    reader_thread.start()
    decoded = 0
    yielded = 0
    pts_missing_count = 0
    last_yielded_pts: float | None = None
    decode_elapsed = 0.0
    try:
        assert proc.stdout is not None
        while True:
            t0 = time.perf_counter()
            raw = _read_exact(proc.stdout, frame_bytes)
            decode_elapsed += time.perf_counter() - t0
            if raw is None:
                if proc.wait(timeout=10) or not decoded:
                    raise PermanentMediaError("video decode failed")
                break
            if len(raw) < frame_bytes:
                raise PermanentMediaError("incomplete video frame")
            decoded += 1
            try:
                pts_val = pts_queue.get(timeout=5.0)
            except queue.Empty:
                pts_val = None
            if pts_val is None:
                pts_missing_count += 1
                if pts_missing_count == 1:
                    logger.warning("ocr_pts_missing decoded=%d fallback=estimated_stride", decoded)
                pts = float(decoded - 1) * stride
            else:
                pts = float(pts_val)
            if last_yielded_pts is not None and pts - last_yielded_pts < stride:
                continue
            arr = (
                np.frombuffer(raw, dtype=np.uint8)
                .reshape((layout.out_height, layout.out_width, 3))
                .copy()
            )
            last_yielded_pts = pts
            yielded += 1
            yield ExtractedFrame(pts=pts, image=arr)
            if yielded >= max_frames:
                break
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        reader_thread.join(timeout=2)
        proc.stdout.close()
        proc.stderr.close()
        if stats_out is not None:
            stats_out["keyframes_decoded"] = decoded
            stats_out["frames_sampled"] = yielded
            stats_out["decode_seconds"] = round(decode_elapsed, 3)
            stats_out["stride_seconds"] = round(stride, 3)
            stats_out["pts_missing_count"] = pts_missing_count
            stats_out["pts_missing"] = pts_missing_count > 0
            if proc.returncode not in (0, None) and decoded == 0:
                stats_out["ffmpeg_stderr"] = " | ".join(stderr_tail[-3:])
