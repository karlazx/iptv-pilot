from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    import numpy as np


@dataclass(frozen=True)
class OcrDetection:
    text: str
    confidence: float
    region: str
    bbox_norm: tuple[float, float, float, float]


class OcrRecognizer(Protocol):
    def recognize(self, image: np.ndarray, *, top_out_height: int) -> list[OcrDetection]: ...


class RapidOcrEngine:
    def __init__(self, *, threads: int = 2) -> None:
        self.threads = max(1, int(threads))
        self._ocr = None

    def _ensure(self):
        if self._ocr is not None:
            return self._ocr
        from rapidocr_onnxruntime import RapidOCR

        kwargs = {
            "use_cls": False,
            "intra_op_num_threads": self.threads,
            "inter_op_num_threads": 1,
            "det_limit_type": "max",
            "det_limit_side_len": 960,
        }
        try:
            engine = RapidOCR(**kwargs)
        except TypeError:
            engine = RapidOCR(use_cls=False, det_limit_type="max", det_limit_side_len=960)
        for attr in ("text_det", "text_rec"):
            comp = getattr(engine, attr, None)
            infer = getattr(comp, "infer", None)
            session = getattr(infer, "session", None)
            if session is not None and hasattr(session, "disable_fallback"):
                try:
                    session.disable_fallback()
                except Exception:
                    pass
        self._ocr = engine
        return self._ocr

    def recognize(self, image: np.ndarray, *, top_out_height: int) -> list[OcrDetection]:
        engine = self._ensure()
        h, w = image.shape[:2]
        raw_result, _ = engine(image, use_det=True, use_cls=False, use_rec=True)
        if not raw_result:
            return []
        detections: list[OcrDetection] = []
        for entry in raw_result:
            if not entry or len(entry) < 3:
                continue
            box, text, score = (entry[0], str(entry[1] or "").strip(), float(entry[2] or 0.0))
            if not text:
                continue
            xs = [float(pt[0]) for pt in box]
            ys = [float(pt[1]) for pt in box]
            x1, y1, x2, y2 = (min(xs), min(ys), max(xs), max(ys))
            cy = (y1 + y2) / 2.0
            region = "top" if top_out_height > 0 and cy < top_out_height else "bottom"
            bbox_norm = (
                max(0.0, min(1.0, x1 / max(1.0, float(w)))),
                max(0.0, min(1.0, y1 / max(1.0, float(h)))),
                max(0.0, min(1.0, x2 / max(1.0, float(w)))),
                max(0.0, min(1.0, y2 / max(1.0, float(h)))),
            )
            detections.append(
                OcrDetection(text=text, confidence=score, region=region, bbox_norm=bbox_norm)
            )
        return detections
