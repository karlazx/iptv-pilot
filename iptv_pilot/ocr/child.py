from __future__ import annotations

import time
from typing import Any

from iptv_pilot.ocr.config import OCRConfig
from iptv_pilot.ocr.engine import OcrDetection, OcrRecognizer, RapidOcrEngine
from iptv_pilot.ocr.extract import (
    compute_roi_layout,
    compute_uniform_stride,
    edge_mask,
    frame_diff,
    iter_keyframe_strips,
    probe_video,
)
from iptv_pilot.ocr.postprocess import (
    FrameOcrObservations,
    build_spans_from_observations,
    compute_dynamic_merge_gap,
)


def process_parts_in_process(
    parts: list[dict[str, Any]],
    *,
    roi: tuple[float, float, float, float],
    config: OCRConfig,
    known_watermarks: set[tuple[str, str]],
    recognizer: OcrRecognizer | None = None,
    progress_sink=None,
) -> dict[str, Any]:
    engine = recognizer or RapidOcrEngine(threads=config.ocr_threads)
    all_spans: list[dict[str, Any]] = []
    all_candidates: list[dict[str, Any]] = []
    total_decode_s = 0.0
    total_ocr_s = 0.0
    total_decoded = 0
    total_sampled = 0
    total_ocr_frames = 0
    total_watermarks_dropped = 0
    pts_missing = False
    codecs: list[str] = []
    ordered_parts = sorted(parts, key=lambda p: float(p.get("offset") or 0.0))
    per_part_budget = max(1, config.max_frames_per_recording // max(1, len(ordered_parts)))
    use_diff_skip = config.diff_threshold > 0.0
    for part in ordered_parts:
        part_path = str(part["path"])
        part_id = str(part.get("id") or "main")
        part_offset = float(part.get("offset") or 0.0)
        meta = probe_video(part_path)
        if meta.codec_name and meta.codec_name not in codecs:
            codecs.append(meta.codec_name)
        layout = compute_roi_layout(meta.width, meta.height, roi, max_width=config.max_width)
        part_stride = compute_uniform_stride(
            meta.duration, config.min_interval_seconds, per_part_budget
        )
        merge_gap_seconds = compute_dynamic_merge_gap(part_stride)
        extract_stats: dict[str, Any] = {}
        observations: list[FrameOcrObservations] = []
        last_mask = None
        last_detections: list[OcrDetection] = []
        part_ocr_frames = 0
        part_ocr_s = 0.0
        part_t0 = time.perf_counter()
        for frame in iter_keyframe_strips(
            part_path,
            layout,
            min_interval_seconds=config.min_interval_seconds,
            max_frames=per_part_budget,
            duration=meta.duration,
            ffmpeg_threads=config.ffmpeg_threads,
            stats_out=extract_stats,
        ):
            if use_diff_skip:
                mask = edge_mask(frame.image)
                should_run = (
                    last_mask is None or frame_diff(last_mask, mask) >= config.diff_threshold
                )
            else:
                mask = None
                should_run = True
            if should_run:
                t0 = time.perf_counter()
                detections = engine.recognize(frame.image, top_out_height=layout.top_out_height)
                part_ocr_s += time.perf_counter() - t0
                part_ocr_frames += 1
                last_mask = mask
                last_detections = detections
            else:
                detections = last_detections
            observations.append(FrameOcrObservations(pts=frame.pts, detections=detections))
            if progress_sink is not None and (
                len(observations) == 1 or len(observations) % 10 == 0
            ):
                partial_spans, _, _ = build_spans_from_observations(
                    observations,
                    part_id=part_id,
                    part_offset=part_offset,
                    min_confidence=config.min_confidence,
                    watermark_frame_ratio=config.watermark_frame_ratio,
                    known_watermarks=known_watermarks,
                    merge_gap_seconds=merge_gap_seconds,
                )
                combined_spans = all_spans + partial_spans
                est_decode_s = max(0.0, time.perf_counter() - part_t0 - part_ocr_s)
                sampled_so_far = total_sampled + len(observations)
                ocr_so_far = total_ocr_frames + part_ocr_frames
                progress_sink(
                    {
                        "spans": combined_spans,
                        "stats": {
                            "codec": ",".join(codecs) or "unknown",
                            "decode_seconds": round(total_decode_s + est_decode_s, 3),
                            "ocr_seconds": round(total_ocr_s + part_ocr_s, 3),
                            "keyframes_decoded": total_decoded + len(observations),
                            "frames_sampled": sampled_so_far,
                            "ocr_frames": ocr_so_far,
                            "skip_ratio": round(1.0 - ocr_so_far / float(sampled_so_far), 3)
                            if sampled_so_far > 0
                            else 0.0,
                            "watermarks_dropped": total_watermarks_dropped,
                            "spans_count": len(combined_spans),
                        },
                    }
                )
        if extract_stats.get("pts_missing"):
            pts_missing = True
        spans, candidates, wm_dropped = build_spans_from_observations(
            observations,
            part_id=part_id,
            part_offset=part_offset,
            min_confidence=config.min_confidence,
            watermark_frame_ratio=config.watermark_frame_ratio,
            known_watermarks=known_watermarks,
            merge_gap_seconds=merge_gap_seconds,
        )
        all_spans.extend(spans)
        all_candidates.extend(
            (
                {
                    "norm_text": c.norm_text,
                    "bbox_key": c.bbox_key,
                    "region": c.region,
                    "frame_ratio": c.frame_ratio,
                }
                for c in candidates
            )
        )
        total_decode_s += float(extract_stats.get("decode_seconds") or 0.0)
        total_ocr_s += part_ocr_s
        total_decoded += int(extract_stats.get("keyframes_decoded") or 0)
        total_sampled += int(extract_stats.get("frames_sampled") or 0)
        total_ocr_frames += part_ocr_frames
        total_watermarks_dropped += wm_dropped
    all_spans.sort(key=lambda row: (row["start"], row["region"], row["text"]))
    skip_ratio = (
        round(1.0 - total_ocr_frames / float(total_sampled), 3) if total_sampled > 0 else 0.0
    )
    return {
        "state": "partial" if pts_missing else "done",
        "spans": all_spans,
        "watermark_candidates": all_candidates,
        "stats": {
            "codec": ",".join(codecs) or "unknown",
            "decode_seconds": round(total_decode_s, 3),
            "ocr_seconds": round(total_ocr_s, 3),
            "keyframes_decoded": total_decoded,
            "frames_sampled": total_sampled,
            "ocr_frames": total_ocr_frames,
            "skip_ratio": skip_ratio,
            "watermarks_dropped": total_watermarks_dropped,
            "spans_count": len(all_spans),
            "pts_missing": pts_missing,
        },
    }
