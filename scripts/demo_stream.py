"""Royalty-free synthetic HLS stream generator for IPTVPilot Demo mode.

Generates local looping HLS streams using FFmpeg's built-in ``testsrc2`` /
``smptebars`` video generators and ``sine`` audio generator, served over a
lightweight stdlib HTTP server inside the Docker Compose demo network.

No external URLs, third-party playlists, broadcast logos, or copyrighted media
are used anywhere.
"""

from __future__ import annotations

import logging
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from iptv_pilot.common.ffmpeg import ffmpeg_environment

logger = logging.getLogger("iptv_pilot.demo_stream")


def resolve_ffmpeg() -> str:
    configured = os.environ.get("FFMPEG_BIN", "").strip()
    if configured and configured.lower() != "auto":
        return configured
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:  # pragma: no cover
        raise RuntimeError("FFmpeg binary not found in PATH or imageio_ffmpeg") from exc


@dataclass(frozen=True)
class SyntheticStreamSpec:
    slug: str
    channel_id: str
    title: str
    video_source: str
    audio_freq: int


DEMO_STREAMS: tuple[SyntheticStreamSpec, ...] = (
    SyntheticStreamSpec(
        slug="demo-tech-live",
        channel_id="DEMO-TECH",
        title="Demo Tech Live",
        video_source="testsrc2=size=1280x720:rate=25",
        audio_freq=440,
    ),
    SyntheticStreamSpec(
        slug="demo-science-brief",
        channel_id="DEMO-SCI",
        title="Demo Science Briefing",
        video_source="smptebars=size=1280x720:rate=25",
        audio_freq=528,
    ),
    SyntheticStreamSpec(
        slug="demo-campus-lecture",
        channel_id="DEMO-CAMPUS",
        title="Demo Campus Lecture",
        video_source="testsrc=size=1280x720:rate=25",
        audio_freq=392,
    ),
)


def _find_drawtext_font() -> str | None:
    candidates = (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
    )
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def build_ffmpeg_hls_command(
    ffmpeg_bin: str,
    spec: SyntheticStreamSpec,
    output_dir: Path,
    *,
    font_path: str | None = None,
) -> list[str]:
    """Build a bounded, low-CPU FFmpeg command producing a rolling local HLS feed."""
    playlist = output_dir / "index.m3u8"
    segment_pattern = output_dir / "seg_%05d.ts"
    vf = "format=yuv420p"
    if font_path:
        safe_title = spec.title.replace(":", r"\:").replace("'", "")
        vf = (
            f"drawbox=x=0:y=h-96:w=w:h=96:color=black@0.68:t=fill,"
            f"drawtext=fontfile={font_path}:text='{safe_title} - Synthetic Royalty-Free Stream':"
            f"fontcolor=white:fontsize=28:x=36:y=h-64,"
            f"format=yuv420p"
        )
    return [
        ffmpeg_bin,
        "-hide_banner",
        "-loglevel",
        "warning",
        "-re",
        "-f",
        "lavfi",
        "-i",
        spec.video_source,
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency={spec.audio_freq}:sample_rate=44100",
        "-vf",
        vf,
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-tune",
        "zerolatency",
        "-b:v",
        "600k",
        "-maxrate",
        "800k",
        "-bufsize",
        "1200k",
        "-g",
        "50",
        "-keyint_min",
        "50",
        "-sc_threshold",
        "0",
        "-threads",
        "1",
        "-c:a",
        "aac",
        "-b:a",
        "64k",
        "-ac",
        "1",
        "-f",
        "hls",
        "-hls_time",
        "4",
        "-hls_list_size",
        "6",
        "-hls_flags",
        "delete_segments+append_list+omit_endlist",
        "-hls_segment_filename",
        str(segment_pattern),
        str(playlist),
    ]


def render_demo_m3u(base_url: str, specs: tuple[SyntheticStreamSpec, ...] = DEMO_STREAMS) -> str:
    """Render a self-contained M3U playlist pointing only to local synthetic streams."""
    base = base_url.rstrip("/")
    lines = ["#EXTM3U"]
    for spec in specs:
        lines.append(
            f'#EXTINF:-1 tvg-id="{spec.channel_id}" tvg-name="{spec.title}" group-title="Demo Synthetic",{spec.title}'
        )
        lines.append(f"{base}/{spec.slug}/index.m3u8")
    return "\n".join(lines) + "\n"


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:  # noqa: A002
        logger.debug(format, *args)

    def do_GET(self) -> None:
        if self.path == "/health":
            body = b'{"status":"ok","mode":"synthetic-demo"}\n'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()

    def end_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()


def _supervise_stream(
    ffmpeg_bin: str,
    spec: SyntheticStreamSpec,
    stream_dir: Path,
    stop_event: threading.Event,
    font_path: str | None,
) -> None:
    stream_dir.mkdir(parents=True, exist_ok=True)
    cmd = build_ffmpeg_hls_command(ffmpeg_bin, spec, stream_dir, font_path=font_path)
    env = ffmpeg_environment(ffmpeg_bin)
    while not stop_event.is_set():
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env)
        logger.info("started synthetic HLS stream slug=%s pid=%s", spec.slug, proc.pid)
        while not stop_event.is_set() and proc.poll() is None:
            time.sleep(0.5)
        if stop_event.is_set():
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            break
        err = (proc.stderr.read() if proc.stderr else b"").decode("utf-8", errors="replace").strip()
        logger.warning("synthetic stream exited slug=%s rc=%s err=%s; restarting", spec.slug, proc.returncode, err[-240:])
        time.sleep(2)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    port = int(os.environ.get("DEMO_STREAM_PORT", "8099"))
    host = os.environ.get("DEMO_STREAM_HOST", "0.0.0.0")
    public_base = os.environ.get("DEMO_STREAM_BASE_URL", f"http://demo-streams:{port}")
    root_env = os.environ.get("DEMO_STREAM_ROOT", "").strip()
    temp_dir: tempfile.TemporaryDirectory[str] | None = None
    if root_env:
        root = Path(root_env)
        root.mkdir(parents=True, exist_ok=True)
    else:
        temp_dir = tempfile.TemporaryDirectory(prefix="iptv-demo-streams-")
        root = Path(temp_dir.name)

    ffmpeg_bin = resolve_ffmpeg()
    font_path = _find_drawtext_font()
    (root / "demo.m3u").write_text(render_demo_m3u(public_base), encoding="utf-8")

    stop_event = threading.Event()
    threads: list[threading.Thread] = []
    for spec in DEMO_STREAMS:
        t = threading.Thread(
            target=_supervise_stream,
            args=(ffmpeg_bin, spec, root / spec.slug, stop_event, font_path),
            daemon=True,
        )
        t.start()
        threads.append(t)

    handler = partial(_QuietHandler, directory=str(root))
    server = ThreadingHTTPServer((host, port), handler)

    def _shutdown(*_args) -> None:
        stop_event.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)
    logger.info("serving synthetic demo HLS streams at http://%s:%d root=%s", host, port, root)
    try:
        server.serve_forever()
    finally:
        stop_event.set()
        for t in threads:
            t.join(timeout=5)
        server.server_close()
        if temp_dir is not None:
            shutil.rmtree(temp_dir.name, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
