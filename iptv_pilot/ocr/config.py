from dataclasses import dataclass


@dataclass(frozen=True)
class OCRConfig:
    max_width: int = 960
    min_interval_seconds: float = 8.0
    max_frames_per_recording: int = 180
    diff_threshold: float = 0.15
    min_confidence: float = 0.72
    ffmpeg_threads: int = 2
    ocr_threads: int = 2
    watermark_frame_ratio: float = 0.6
