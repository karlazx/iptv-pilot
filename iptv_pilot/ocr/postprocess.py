from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

from iptv_pilot.common.chinese import simplified
from iptv_pilot.ocr.engine import OcrDetection

_TIME_OR_DATE_RE = re.compile(
    "^(?:\\d{1,2}[:：]\\d{2}(?:[:：]\\d{2})?|\\d{4}[-/.年]\\d{1,2}[-/.月]\\d{1,2}日?|\\d{1,2}[-/.月]\\d{1,2}日?)$"
)
_PUNCT_ONLY_RE = re.compile("^[\\W_]+$", re.UNICODE)
_WHITESPACE_RE = re.compile("\\s+")
_STRIP_PUNCT_RE = re.compile("[\\W_]+", re.UNICODE)


def compute_dynamic_merge_gap(
    stride_seconds: float, *, minimum_seconds: float = 12.0, multiplier: float = 2.5
) -> float:
    return round(max(float(minimum_seconds), float(stride_seconds) * float(multiplier)), 2)


def _compact_compare_text(text: str) -> str:
    return _STRIP_PUNCT_RE.sub("", normalize_ocr_text(text)).casefold()


def filter_redundant_spoken_spans(
    spans: list[dict[str, Any]],
    transcript_segments: list[dict[str, Any]] | None,
    *,
    min_chars: int = 8,
    overlap_window_seconds: float = 5.0,
) -> tuple[list[dict[str, Any]], int]:
    if not spans or not transcript_segments:
        return (list(spans), 0)
    normalized_asr: list[tuple[float, float, str]] = []
    for seg in transcript_segments:
        if not isinstance(seg, dict):
            continue
        clean = _compact_compare_text(str(seg.get("text") or ""))
        if not clean:
            continue
        try:
            st = float(seg.get("start", 0.0))
            et = max(st, float(seg.get("end", st)))
        except (TypeError, ValueError):
            continue
        normalized_asr.append((st, et, clean))
    if not normalized_asr:
        return (list(spans), 0)
    kept: list[dict[str, Any]] = []
    dropped = 0
    for span in spans:
        ocr_clean = _compact_compare_text(str(span.get("text") or ""))
        if len(ocr_clean) < min_chars:
            kept.append(span)
            continue
        try:
            s_start = float(span.get("start", 0.0)) - overlap_window_seconds
            s_end = (
                max(float(span.get("start", 0.0)), float(span.get("end", 0.0)))
                + overlap_window_seconds
            )
        except (TypeError, ValueError):
            kept.append(span)
            continue
        window_asr = "".join(
            (asr_txt for a_st, a_et, asr_txt in normalized_asr if a_et >= s_start and a_st <= s_end)
        )
        if window_asr and ocr_clean in window_asr:
            dropped += 1
            continue
        kept.append(span)
    return (kept, dropped)


@dataclass(frozen=True)
class FrameOcrObservations:
    pts: float
    detections: list[OcrDetection]


@dataclass(frozen=True)
class WatermarkCandidate:
    norm_text: str
    bbox_key: str
    region: str
    frame_ratio: float


def normalize_ocr_text(raw: str) -> str:
    text = _WHITESPACE_RE.sub(" ", str(raw or "")).strip()
    if not text:
        return ""
    return simplified(text)


def is_noise_text(text: str) -> bool:
    if not text or len(text) < 2:
        return True
    if _PUNCT_ONLY_RE.match(text):
        return True
    if _TIME_OR_DATE_RE.match(text):
        return True
    return False


def quantize_bbox(bbox_norm: tuple[float, float, float, float]) -> str:
    x1, y1, x2, y2 = bbox_norm
    cx = round((x1 + x2) / 2.0 * 20)
    cy = round((y1 + y2) / 2.0 * 20)
    bw = round((x2 - x1) * 10)
    bh = round((y2 - y1) * 10)
    return f"{cx}:{cy}:{bw}:{bh}"


def _similarity(a: str, b: str) -> float:
    if a == b:
        return 1.0
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def _detect_scrolling_tickers(observations: list[FrameOcrObservations]) -> set[tuple[int, int]]:
    suppressed: set[tuple[int, int]] = set()
    for idx in range(len(observations) - 1):
        cur = observations[idx]
        nxt = observations[idx + 1]
        if nxt.pts - cur.pts > 12.0:
            continue
        for i, d1 in enumerate(cur.detections):
            if d1.region != "bottom" or d1.bbox_norm[1] < 0.86:
                continue
            cx1 = (d1.bbox_norm[0] + d1.bbox_norm[2]) / 2.0
            cy1 = (d1.bbox_norm[1] + d1.bbox_norm[3]) / 2.0
            t1 = normalize_ocr_text(d1.text)
            if len(t1) < 4:
                continue
            for j, d2 in enumerate(nxt.detections):
                if d2.region != "bottom" or d2.bbox_norm[1] < 0.86:
                    continue
                cx2 = (d2.bbox_norm[0] + d2.bbox_norm[2]) / 2.0
                cy2 = (d2.bbox_norm[1] + d2.bbox_norm[3]) / 2.0
                if abs(cy2 - cy1) <= 0.025 and abs(cx2 - cx1) >= 0.04:
                    t2 = normalize_ocr_text(d2.text)
                    if _similarity(t1, t2) >= 0.45 or t1[:4] in t2 or t2[:4] in t1:
                        suppressed.add((idx, i))
                        suppressed.add((idx + 1, j))
    return suppressed


def build_spans_from_observations(
    observations: list[FrameOcrObservations],
    *,
    part_id: str = "main",
    part_offset: float = 0.0,
    min_confidence: float = 0.72,
    watermark_frame_ratio: float = 0.6,
    known_watermarks: set[tuple[str, str]] | None = None,
    merge_gap_seconds: float = 12.0,
    merge_similarity: float = 0.85,
) -> tuple[list[dict[str, Any]], list[WatermarkCandidate], int]:
    total_frames = len(observations)
    if total_frames == 0:
        return ([], [], 0)
    ticker_indices = _detect_scrolling_tickers(observations)
    known = known_watermarks or set()
    cleaned_frames: list[tuple[float, list[tuple[str, float, str, str]]]] = []
    bbox_clusters: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    watermark_fuzzy_threshold = 0.5
    for frame_idx, obs in enumerate(observations):
        items: list[tuple[str, float, str, str]] = []
        seen_in_frame: set[tuple[str, str]] = set()
        for det_idx, det in enumerate(obs.detections):
            if (frame_idx, det_idx) in ticker_indices:
                continue
            if det.confidence < min_confidence:
                continue
            text = normalize_ocr_text(det.text)
            if is_noise_text(text):
                continue
            norm_key = text.casefold()
            if (det.region, norm_key) in seen_in_frame:
                continue
            seen_in_frame.add((det.region, norm_key))
            bkey = quantize_bbox(det.bbox_norm)
            items.append((text, det.confidence, det.region, bkey))
            if len(text) <= 12:
                clusters = bbox_clusters[bkey, det.region]
                target = None
                for cluster in clusters:
                    if _similarity(cluster["rep"], norm_key) >= watermark_fuzzy_threshold:
                        target = cluster
                        break
                if target is None:
                    clusters.append(
                        {"rep": norm_key, "counts": {norm_key: 1}, "frames": {frame_idx}}
                    )
                else:
                    target["frames"].add(frame_idx)
                    target["counts"][norm_key] = target["counts"].get(norm_key, 0) + 1
                    target["rep"] = max(target["counts"], key=lambda k: target["counts"][k])
        cleaned_frames.append((obs.pts, items))
    candidates: list[WatermarkCandidate] = []
    if total_frames >= 3:
        for (bkey, region), clusters in bbox_clusters.items():
            for cluster in clusters:
                ratio = len(cluster["frames"]) / float(total_frames)
                if ratio >= watermark_frame_ratio:
                    candidates.append(
                        WatermarkCandidate(
                            norm_text=cluster["rep"],
                            bbox_key=bkey,
                            region=region,
                            frame_ratio=round(ratio, 3),
                        )
                    )
    known_by_bbox: dict[str, list[str]] = defaultdict(list)
    for wm_text, wm_bkey in known:
        known_by_bbox[wm_bkey].append(wm_text)

    def _is_known_watermark(norm_key: str, bkey: str) -> bool:
        if (norm_key, bkey) in known:
            return True
        if len(norm_key) <= 12:
            for wm_text in known_by_bbox.get(bkey, ()):
                if _similarity(wm_text, norm_key) >= watermark_fuzzy_threshold:
                    return True
        return False

    active_spans: list[dict[str, Any]] = []
    completed_spans: list[dict[str, Any]] = []
    watermarks_dropped = 0
    for pts, items in cleaned_frames:
        still_active: list[dict[str, Any]] = []
        for span in active_spans:
            if pts - span["media_end"] > merge_gap_seconds:
                completed_spans.append(span)
            else:
                still_active.append(span)
        active_spans = still_active
        for text, conf, region, bkey in items:
            norm_key = text.casefold()
            if _is_known_watermark(norm_key, bkey):
                watermarks_dropped += 1
                continue
            matched = None
            for span in active_spans:
                if span["region"] != region:
                    continue
                if _similarity(span["_norm"], norm_key) >= merge_similarity:
                    matched = span
                    break
            if matched is not None:
                matched["media_end"] = max(matched["media_end"], pts)
                matched["end"] = round(part_offset + matched["media_end"], 2)
                if conf > matched["confidence"]:
                    matched["text"] = text
                    matched["_norm"] = norm_key
                    matched["confidence"] = round(conf, 4)
            else:
                active_spans.append(
                    {
                        "start": round(part_offset + pts, 2),
                        "end": round(part_offset + pts, 2),
                        "part_id": part_id,
                        "media_start": round(pts, 2),
                        "media_end": round(pts, 2),
                        "region": region,
                        "text": text,
                        "confidence": round(conf, 4),
                        "_norm": norm_key,
                    }
                )
    completed_spans.extend(active_spans)
    completed_spans.sort(key=lambda row: (row["start"], row["region"], row["text"]))
    for row in completed_spans:
        row.pop("_norm", None)
    return (completed_spans, candidates, watermarks_dropped)
