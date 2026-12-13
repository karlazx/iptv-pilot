"""Download INT8 SenseVoiceSmall + Silero VAD ONNX weights for sherpa_sensevoice backend."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import httpx

DEFAULT_OUT = "/root/.cache/sherpa-onnx/sense-voice"
FILES = {
    "tokens.txt": [
        "https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main/tokens.txt",
        "https://hf-mirror.com/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main/tokens.txt",
    ],
    "model.int8.onnx": [
        "https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main/model.int8.onnx",
        "https://hf-mirror.com/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main/model.int8.onnx",
    ],
    "silero_vad.onnx": [
        "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx",
    ],
}


def download_file(urls: list[str], dest: Path, *, force: bool = False) -> None:
    if dest.is_file() and dest.stat().st_size > 1000 and not force:
        print(f"cached: {dest} ({dest.stat().st_size / 1e6:.1f} MB)")
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    last_error: Exception | None = None
    for url in urls:
        try:
            print(f"downloading {url} -> {dest}", flush=True)
            tmp = dest.with_suffix(dest.suffix + ".part")
            with httpx.Client(follow_redirects=True, timeout=180.0) as client:
                with client.stream("GET", url) as resp:
                    resp.raise_for_status()
                    with open(tmp, "wb") as handle:
                        for chunk in resp.iter_bytes(1024 * 1024):
                            handle.write(chunk)
            tmp.replace(dest)
            print(f"saved: {dest} ({dest.stat().st_size / 1e6:.1f} MB)", flush=True)
            return
        except Exception as exc:
            last_error = exc
            print(f"mirror failed ({url}): {exc}", file=sys.stderr, flush=True)
    raise RuntimeError(f"failed to download {dest.name}: {last_error}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch SenseVoiceSmall INT8 + Silero VAD models.")
    parser.add_argument(
        "--out-dir",
        default=os.getenv("ASR_SENSEVOICE_MODEL", "").strip() or DEFAULT_OUT,
        help="Destination directory for model.int8.onnx, tokens.txt, and silero_vad.onnx",
    )
    parser.add_argument("--force", action="store_true", help="Re-download existing files")
    args = parser.parse_args()
    out_dir = Path(args.out_dir)
    for name, urls in FILES.items():
        download_file(urls, out_dir / name, force=args.force)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
