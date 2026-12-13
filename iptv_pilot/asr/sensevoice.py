"""Local CPU INT8 SenseVoiceSmall ASR engine backed by sherpa-onnx + Silero VAD."""

from __future__ import annotations

import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)

DEFAULT_MODEL_DIR = "/root/.cache/sherpa-onnx/sense-voice"
DEFAULT_VAD_PATH = "/root/.cache/sherpa-onnx/silero_vad.onnx"
_SUPPORTED_LANGUAGES = {"zh", "en", "ja", "ko", "yue"}


def resolve_model_paths() -> tuple[Path, Path, Path | None]:
    model_dir = Path(os.getenv("ASR_SENSEVOICE_MODEL", "").strip() or DEFAULT_MODEL_DIR)
    if not model_dir.is_dir():
        raise RuntimeError(f"SenseVoice model directory not found: {model_dir}")
    onnx_file = model_dir / "model.int8.onnx"
    if not onnx_file.is_file():
        fallback = model_dir / "model.onnx"
        if fallback.is_file():
            onnx_file = fallback
        else:
            raise RuntimeError(f"SenseVoice ONNX model missing in {model_dir} (expected model.int8.onnx)")
    tokens_file = model_dir / "tokens.txt"
    if not tokens_file.is_file():
        raise RuntimeError(f"SenseVoice tokens.txt missing in {model_dir}")

    vad_env = os.getenv("ASR_VAD_MODEL", "").strip()
    vad_candidates = [Path(vad_env)] if vad_env else [model_dir / "silero_vad.onnx", Path(DEFAULT_VAD_PATH)]
    vad_file = next((p for p in vad_candidates if p.is_file()), None)
    return onnx_file, tokens_file, vad_file


class SenseVoiceEngine:
    """Non-autoregressive ZH/EN/YUE/JA/KO ASR engine using batch_size=1 for optimal CPU latency."""

    def __init__(self, *, cpu_threads: int = 4, language: str = ""):
        import sherpa_onnx

        onnx_file, tokens_file, vad_file = resolve_model_paths()
        lang = (language or "").strip().lower()
        self.language = lang if lang in _SUPPORTED_LANGUAGES else "auto"
        self.cpu_threads = max(1, int(cpu_threads))
        self.vad_file = vad_file
        self.model_file = onnx_file
        self._sherpa = sherpa_onnx
        self._recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=str(onnx_file),
            tokens=str(tokens_file),
            num_threads=self.cpu_threads,
            use_itn=True,
            language=self.language,
            debug=False,
        )
        logger.info(
            "Loaded SenseVoiceSmall (%s, threads=%d, lang=%s, vad=%s)",
            onnx_file.name,
            self.cpu_threads,
            self.language,
            str(vad_file) if vad_file else "faster_whisper_fallback",
        )

    def _segment_speech(self, audio, sr: int = 16000) -> list[tuple[float, float, object]]:
        import numpy as np

        samples = np.asarray(audio, dtype=np.float32)
        if samples.size == 0:
            return []
        if self.vad_file is not None:
            cfg = self._sherpa.VadModelConfig()
            cfg.silero_vad.model = str(self.vad_file)
            cfg.silero_vad.threshold = 0.5
            cfg.silero_vad.min_silence_duration = 0.35
            cfg.silero_vad.min_speech_duration = 0.25
            cfg.silero_vad.max_speech_duration = 15.0
            cfg.sample_rate = sr
            vad = self._sherpa.VoiceActivityDetector(cfg, buffer_size_in_seconds=120)
            ws = cfg.silero_vad.window_size
            chunks: list[tuple[float, float, object]] = []
            for pos in range(0, len(samples), ws):
                frame = samples[pos:pos + ws]
                if len(frame) < ws:
                    frame = np.pad(frame, (0, ws - len(frame)))
                vad.accept_waveform(frame)
                while not vad.empty():
                    seg = vad.front
                    chunks.append((
                        seg.start / sr,
                        (seg.start + len(seg.samples)) / sr,
                        np.array(seg.samples, dtype=np.float32),
                    ))
                    vad.pop()
            vad.flush()
            while not vad.empty():
                seg = vad.front
                chunks.append((
                    seg.start / sr,
                    (seg.start + len(seg.samples)) / sr,
                    np.array(seg.samples, dtype=np.float32),
                ))
                vad.pop()
            return chunks

        # Fallback: reuse Silero VAD bundled with faster-whisper if silero_vad.onnx is absent.
        from faster_whisper.vad import VadOptions, get_speech_timestamps

        regions = get_speech_timestamps(
            samples,
            VadOptions(
                min_silence_duration_ms=350,
                min_speech_duration_ms=250,
                max_speech_duration_s=15.0,
            ),
        )
        return [
            (r["start"] / sr, r["end"] / sr, samples[r["start"]:r["end"]])
            for r in regions
            if r["end"] > r["start"]
        ]

    def transcribe(self, audio, *, words: bool = False) -> list[dict]:
        sr = 16000
        chunks = self._segment_speech(audio, sr=sr)
        if not chunks:
            return []
        output: list[dict] = []
        # Always decode strictly with batch_size=1 to avoid mix-length quadratic padding blowup.
        for start_s, end_s, chunk_audio in chunks:
            stream = self._recognizer.create_stream()
            stream.accept_waveform(sr, chunk_audio)
            self._recognizer.decode_stream(stream)
            result = stream.result
            text = (getattr(result, "text", "") or "").strip()
            if not text:
                continue
            if words:
                tokens = list(getattr(result, "tokens", None) or [])
                timestamps = list(getattr(result, "timestamps", None) or [])
                if tokens and len(tokens) == len(timestamps):
                    for idx, (tok, ts) in enumerate(zip(tokens, timestamps)):
                        piece = str(tok).strip()
                        if not piece:
                            continue
                        w_start = start_s + float(ts)
                        w_end = (
                            start_s + float(timestamps[idx + 1])
                            if idx + 1 < len(timestamps)
                            else end_s
                        )
                        output.append({
                            "start": round(w_start, 3),
                            "end": round(max(w_start + 0.02, min(end_s, w_end)), 3),
                            "text": piece,
                            "word": True,
                        })
                    continue
                output.append({"start": round(start_s, 3), "end": round(end_s, 3), "text": text, "word": True})
            else:
                output.append({"start": round(start_s, 3), "end": round(end_s, 3), "text": text})
        return output
