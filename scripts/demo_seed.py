"""Seed idempotent, royalty-free synthetic demo data for IPTVPilot.

Populates MongoDB and local media directories with neutral virtual channels,
multi-source health/cooldown states, Live Watch rules and evidence hits,
completed recordings with full Simplified Chinese transcripts and traceable
AI summaries (with verbatim ``evidence.quote`` timestamps), and system status
metadata so first-time users can explore every screen within 60 seconds without
any external IPTV stream or LLM API key.
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from bson import ObjectId

from iptv_pilot.common.db import connect_database
from iptv_pilot.common.ffmpeg import ffmpeg_environment
from iptv_pilot.llm.traceable import identify, normalize_chapters, topic_chapters
from iptv_pilot.sources.models import make_source
from scripts.demo_stream import resolve_ffmpeg

logger = logging.getLogger("iptv_pilot.demo_seed")

DEMO_TAG = "demo_seed_v1"

# Stable deterministic ObjectIds so re-running demo_seed.py is strictly idempotent.
REC_TECH_ID = ObjectId("69d000000000000000000001")
REC_SCI_ID = ObjectId("69d000000000000000000002")
REC_CAMPUS_ID = ObjectId("69d000000000000000000003")

TR_TECH_ID = ObjectId("69d000000000000000000101")
TR_SCI_ID = ObjectId("69d000000000000000000102")

SUM_TECH_ID = ObjectId("69d000000000000000000201")
SUM_SCI_ID = ObjectId("69d000000000000000000202")

SUB_TECH_ID = ObjectId("69d000000000000000000301")
SUB_SCI_ID = ObjectId("69d000000000000000000302")

WATCH_RULE_TECH_ID = ObjectId("69d000000000000000000401")
WATCH_RULE_SCI_ID = ObjectId("69d000000000000000000402")

WATCH_TERM_OPENVINO_ID = ObjectId("69d000000000000000000501")
WATCH_TERM_VAAPI_ID = ObjectId("69d000000000000000000502")
WATCH_TERM_AGENT_ID = ObjectId("69d000000000000000000503")

WATCH_EVT_1_ID = ObjectId("69d000000000000000000601")
WATCH_EVT_2_ID = ObjectId("69d000000000000000000602")
WATCH_EVT_3_ID = ObjectId("69d000000000000000000603")


def _stable_source_id(key: str) -> str:
    return hashlib.sha256(f"{DEMO_TAG}:{key}".encode()).hexdigest()[:32]


def _generate_synthetic_media(
    recordings_root: Path,
    watch_media_root: Path,
    *,
    skip_media: bool = False,
) -> dict[str, str]:
    """Create lightweight synthetic MP4 clips and JPEG keyframes using FFmpeg."""
    rec_tech = recordings_root / "DEMO-TECH" / "demo-tech-summit-2026.mp4"
    rec_sci = recordings_root / "DEMO-SCI" / "demo-science-brief-2026.mp4"
    watch_clip_1 = watch_media_root / "evidence" / "demo-hit-openvino.mp4"
    watch_clip_2 = watch_media_root / "evidence" / "demo-hit-vaapi.mp4"
    watch_clip_3 = watch_media_root / "evidence" / "demo-hit-agent.mp4"
    shot_1a = watch_media_root / "evidence" / "demo-hit-openvino-1.jpg"
    shot_1b = watch_media_root / "evidence" / "demo-hit-openvino-2.jpg"
    shot_2a = watch_media_root / "evidence" / "demo-hit-vaapi-1.jpg"
    shot_3a = watch_media_root / "evidence" / "demo-hit-agent-1.jpg"

    paths = {
        "rec_tech": str(rec_tech),
        "rec_sci": str(rec_sci),
        "watch_clip_1": "evidence/demo-hit-openvino.mp4",
        "watch_clip_2": "evidence/demo-hit-vaapi.mp4",
        "watch_clip_3": "evidence/demo-hit-agent.mp4",
        "shot_1a": "evidence/demo-hit-openvino-1.jpg",
        "shot_1b": "evidence/demo-hit-openvino-2.jpg",
        "shot_2a": "evidence/demo-hit-vaapi-1.jpg",
        "shot_3a": "evidence/demo-hit-agent-1.jpg",
    }
    if skip_media:
        return paths

    ffmpeg_bin = resolve_ffmpeg()
    ff_env = ffmpeg_environment(ffmpeg_bin)
    font_candidates = (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    )
    font_path = next((p for p in font_candidates if os.path.isfile(p)), None)

    def _vf(label: str) -> str:
        if not font_path:
            return "format=yuv420p"
        safe = label.replace(":", r"\:").replace("'", "")
        return (
            f"drawbox=x=0:y=h-88:w=w:h=88:color=black@0.72:t=fill,"
            f"drawtext=fontfile={font_path}:text='{safe}':fontcolor=white:fontsize=26:x=32:y=h-58,"
            f"format=yuv420p"
        )

    def _make_mp4(target: Path, src: str, freq: int, duration: int, label: str) -> None:
        if target.is_file() and target.stat().st_size > 1024:
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"{src}:duration={duration}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={freq}:sample_rate=44100:duration={duration}",
            "-vf",
            _vf(label),
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "30",
            "-c:a",
            "aac",
            "-b:a",
            "64k",
            "-movflags",
            "+faststart",
            str(target),
        ]
        subprocess.run(cmd, check=True, timeout=60, env=ff_env)

    def _make_jpg(target: Path, src: str, label: str) -> None:
        if target.is_file() and target.stat().st_size > 256:
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            src,
            "-frames:v",
            "1",
            "-vf",
            _vf(label),
            "-q:v",
            "4",
            str(target),
        ]
        subprocess.run(cmd, check=True, timeout=30, env=ff_env)

    _make_mp4(rec_tech, "testsrc2=size=960x540:rate=25", 440, 36, "Demo Tech Live - Open Source NAS Summit 2026")
    _make_mp4(rec_sci, "smptebars=size=960x540:rate=25", 528, 30, "Demo Science Briefing - Edge AI Speech Review")
    _make_mp4(watch_clip_1, "testsrc2=size=960x540:rate=25", 440, 18, "Live Watch Hit - OpenVINO iGPU ASR")
    _make_mp4(watch_clip_2, "testsrc=size=960x540:rate=25", 494, 16, "Live Watch Hit - VAAPI 19.3x Hardware Encode")
    _make_mp4(watch_clip_3, "smptebars=size=960x540:rate=25", 528, 16, "Live Watch Hit - Local AI Agent Workflow")

    _make_jpg(shot_1a, "testsrc2=size=960x540:rate=1", "Keyword Hit: OpenVINO - T+00:08")
    _make_jpg(shot_1b, "smptebars=size=960x540:rate=1", "Keyword Hit: OpenVINO - T+00:14")
    _make_jpg(shot_2a, "testsrc=size=960x540:rate=1", "Keyword Hit: VAAPI - T+00:06")
    _make_jpg(shot_3a, "smptebars=size=960x540:rate=1", "Keyword Hit: AI Agent - T+00:09")
    return paths


def _normalize_demo_locale(raw: str | None) -> str:
    value = (raw or "zh-CN").strip().lower().replace("_", "-")
    if value == "en" or value.startswith("en-"):
        return "en"
    return "zh-CN"


def _build_demo_dataset_en(
    *,
    now: datetime,
    base: str,
    media: dict[str, str],
) -> dict[str, list[dict[str, Any]]]:
    """Build deterministic, 100% synthetic English demo documents matching live schemas."""
    channels = [
        {
            "channel_id": "DEMO-TECH",
            "name": "Demo Tech Live",
            "category": "地方与其他",
            "enabled": True,
            "m3u_url": f"{base}/demo-tech-live/index.m3u8",
            "source_policy": "auto",
            "preferred_source_id": _stable_source_id("tech-primary"),
            "active_source_id": _stable_source_id("tech-primary"),
            "catchup": {"enabled": True, "mode": "append", "days": 7, "health": "ok"},
            "demo": DEMO_TAG,
            "updated_at": now,
        },
        {
            "channel_id": "DEMO-SCI",
            "name": "Demo Science Briefing",
            "category": "地方与其他",
            "enabled": True,
            "m3u_url": f"{base}/demo-science-brief/index.m3u8",
            "source_policy": "locked_primary",
            "preferred_source_id": _stable_source_id("sci-primary"),
            "active_source_id": _stable_source_id("sci-primary"),
            "demo": DEMO_TAG,
            "updated_at": now,
        },
        {
            "channel_id": "DEMO-CAMPUS",
            "name": "Demo Campus Lecture",
            "category": "地方与其他",
            "enabled": True,
            "m3u_url": f"{base}/demo-campus-lecture/index.m3u8",
            "source_policy": "auto",
            "preferred_source_id": _stable_source_id("campus-primary"),
            "active_source_id": _stable_source_id("campus-primary"),
            "demo": DEMO_TAG,
            "updated_at": now,
        },
    ]

    def _src(
        key: str,
        channel_id: str,
        url: str,
        label: str,
        *,
        priority: int,
        locked: bool,
        preferred: bool,
        current: bool,
        score: int,
        attempts: int,
        bitrate_kbps: int = 2400,
        last_error: str | None = None,
        cooldown_minutes: int | None = None,
    ) -> dict[str, Any]:
        doc = make_source(
            channel_id=channel_id,
            url=url,
            label=label,
            origin="custom",
            kind="m3u",
            provider="demo-synthetic",
            priority=priority,
            locked=locked,
            enabled=True,
        )
        doc["source_id"] = _stable_source_id(key)
        doc["preferred"] = preferred
        doc["current"] = current
        doc["last_ok_at"] = now - timedelta(minutes=3) if not last_error else now - timedelta(hours=3)
        doc["last_error"] = last_error
        doc["quality"] = {
            "ok": not bool(last_error),
            "width": 1280,
            "height": 720,
            "fps": 25.0,
            "codec": "h264",
            "bitrate_kbps": bitrate_kbps,
            "score": score,
            "measured_at": now - timedelta(minutes=5),
        }
        doc["recording_health"] = {
            "score": score,
            "attempts": attempts,
            "successes": max(0, round(attempts * score / 100.0)),
            "updated_at": now - timedelta(minutes=12),
        }
        if cooldown_minutes is not None:
            doc["early_exit_cooldown_until"] = now + timedelta(minutes=cooldown_minutes)
            doc["fail_count"] = 2
            doc["last_fail_at"] = now - timedelta(minutes=18)
        doc["demo"] = DEMO_TAG
        return doc

    sources = [
        _src(
            "tech-primary",
            "DEMO-TECH",
            f"{base}/demo-tech-live/index.m3u8",
            "Primary · Local synthetic HLS (720p)",
            priority=0,
            locked=False,
            preferred=True,
            current=True,
            score=98,
            attempts=24,
            bitrate_kbps=2600,
        ),
        _src(
            "tech-backup",
            "DEMO-TECH",
            f"{base}/demo-tech-live/index.m3u8?line=backup",
            "Backup · Simulated failover line",
            priority=1,
            locked=False,
            preferred=False,
            current=False,
            score=62,
            attempts=8,
            bitrate_kbps=1800,
            last_error="stream stalled > 45s (synthetic failover simulation)",
            cooldown_minutes=95,
        ),
        _src(
            "sci-primary",
            "DEMO-SCI",
            f"{base}/demo-science-brief/index.m3u8",
            "Locked Primary · Synthetic science stream (720p)",
            priority=0,
            locked=True,
            preferred=True,
            current=True,
            score=96,
            attempts=18,
            bitrate_kbps=2200,
        ),
        _src(
            "sci-backup",
            "DEMO-SCI",
            f"{base}/demo-science-brief/index.m3u8?line=backup",
            "Backup · Synthetic redundant feed",
            priority=1,
            locked=False,
            preferred=False,
            current=False,
            score=89,
            attempts=10,
            bitrate_kbps=2000,
        ),
        _src(
            "campus-primary",
            "DEMO-CAMPUS",
            f"{base}/demo-campus-lecture/index.m3u8",
            "Primary · Campus open lecture test stream",
            priority=0,
            locked=False,
            preferred=True,
            current=True,
            score=94,
            attempts=14,
            bitrate_kbps=2100,
        ),
        _src(
            "campus-backup",
            "DEMO-CAMPUS",
            f"{base}/demo-campus-lecture/index.m3u8?line=backup",
            "Backup · Low-bitrate fallback feed",
            priority=1,
            locked=False,
            preferred=False,
            current=False,
            score=82,
            attempts=6,
            bitrate_kbps=1200,
        ),
    ]

    tech_segments = identify([
        {
            "start": 2.0,
            "end": 10.5,
            "text": "Welcome to the 2026 Open Source NAS Summit, demonstrating local AI recording and speech transcription on a low-power Intel N305.",
        },
        {
            "start": 11.0,
            "end": 19.5,
            "text": "With Intel OpenVINO iGPU acceleration enabled, Whisper transcription drops roughly 49% in latency and processes a 118-minute capture inside a 3 GiB RAM cap without OOM.",
        },
        {
            "start": 20.0,
            "end": 28.0,
            "text": "For compression, Intel VAAPI hardware encoding achieves 19.3x real-time during the 01:00 to 06:30 overnight window while reclaiming raw TS files safely.",
        },
        {
            "start": 28.5,
            "end": 35.0,
            "text": "Finally, four lightweight core extension hooks let developers mount local RAG Q&A or custom notification bots without forking upstream code.",
        },
    ])

    tech_evidence = [
        {
            "point_index": 0,
            "segment_id": tech_segments[1]["id"],
            "quote": "Whisper transcription drops roughly 49% in latency and processes a 118-minute capture inside a 3 GiB RAM cap without OOM.",
            "start": tech_segments[1]["start"],
            "end": tech_segments[1]["end"],
            "part_id": "main",
            "media_start": tech_segments[1]["start"],
            "media_end": tech_segments[1]["end"],
        },
        {
            "point_index": 1,
            "segment_id": tech_segments[2]["id"],
            "quote": "Intel VAAPI hardware encoding achieves 19.3x real-time during the 01:00 to 06:30 overnight window while reclaiming raw TS files safely.",
            "start": tech_segments[2]["start"],
            "end": tech_segments[2]["end"],
            "part_id": "main",
            "media_start": tech_segments[2]["start"],
            "media_end": tech_segments[2]["end"],
        },
        {
            "point_index": 2,
            "segment_id": tech_segments[3]["id"],
            "quote": "four lightweight core extension hooks let developers mount local RAG Q&A or custom notification bots without forking upstream code.",
            "start": tech_segments[3]["start"],
            "end": tech_segments[3]["end"],
            "part_id": "main",
            "media_start": tech_segments[3]["start"],
            "media_end": tech_segments[3]["end"],
        },
    ]
    tech_key_points = [
        "CPU-only SenseVoiceSmall INT8 runs at 15x-23x (~520 MiB RAM), or switch to Intel OpenVINO iGPU (-49% latency, 3 GiB cap, zero OOM).",
        "Intel VAAPI hardware encoding reaches 19.3x real-time inside the 01:00-06:30 window with opt-in knowledge-preserving media purge.",
        "Four lightweight extension hooks and HTTP contracts support zero-fork local RAG or external assistant microservices.",
    ]
    tech_seg_by_id = {seg["id"]: seg for seg in tech_segments}
    tech_chapters = normalize_chapters(
        [
            {
                "title": "N305 Self-Hosted DVR Base",
                "summary": "Overview of local AI capture, 0.31s HLS cold start, and 7-day catchup on Intel N305.",
                "segment_id": tech_segments[0]["id"],
            },
            {
                "title": "OpenVINO & Dual ASR Engines",
                "summary": "OpenVINO iGPU cuts transcription latency 49% inside a 3 GiB memory budget.",
                "segment_id": tech_segments[1]["id"],
            },
            {
                "title": "19.3x VAAPI Overnight Window",
                "summary": "Hardware transcoding compresses captures overnight and safely reclaims raw TS files.",
                "segment_id": tech_segments[2]["id"],
            },
            {
                "title": "Zero-Fork Extension Hooks",
                "summary": "Four core hooks mount custom RAG services, bots, and settings panels cleanly.",
                "segment_id": tech_segments[3]["id"],
            },
        ],
        tech_seg_by_id,
    )
    tech_summary = {
        "_id": SUM_TECH_ID,
        "recording_id": REC_TECH_ID,
        "transcript_id": TR_TECH_ID,
        "program_title": "Open Source Tech Summit 2026: Low-Power NAS AI DVR",
        "channel_id": "DEMO-TECH",
        "start_time": now - timedelta(hours=2),
        "summary_text": "This synthetic demo showcases self-hosted AI recording on a low-power Intel N305 NAS: OpenVINO iGPU cuts transcription time by ~49% within 3 GiB RAM (alongside CPU-only SenseVoiceSmall INT8 at 15x-23x), VAAPI encodes at 19.3x overnight, and four extension hooks enable zero-fork customization.",
        "key_points": tech_key_points,
        "entities": ["Intel N305", "SenseVoiceSmall", "OpenVINO", "VAAPI", "IPTVPilot"],
        "follow_up": "Click any entity chip below to search digests, query the 7-day guide, or add a Live Watch term.",
        "evidence": tech_evidence,
        "unlocated_points": [],
        "chapters": tech_chapters,
        "transcript_revision": 1,
        "incomplete": False,
        "pushed": True,
        "ready_for_push": True,
        "push_processed": True,
        "outdated": False,
        "llm_provider": "mock",
        "llm_model": "demo-synthetic-v1",
        "llm_usage": {
            "calls": 1,
            "prompt_tokens": 1840,
            "cached_prompt_tokens": 0,
            "completion_tokens": 486,
            "reasoning_tokens": 0,
            "total_tokens": 2326,
        },
        "created_at": now - timedelta(hours=1, minutes=40),
        "demo": DEMO_TAG,
    }

    sci_segments = identify([
        {
            "start": 1.5,
            "end": 10.0,
            "text": "This science briefing covers real-time keyword watching across multiple live feeds using rolling buffers and local speech recognition without archiving all-day video.",
        },
        {
            "start": 10.5,
            "end": 19.5,
            "text": "When transcripts match custom terms such as AI Agent or Whisper, the system captures surrounding evidence clips and keyframe snapshots within a daily alert budget.",
        },
        {
            "start": 20.0,
            "end": 28.5,
            "text": "All media and transcripts stay inside your trusted LAN, backed by a 45-second FFmpeg stall watchdog and tiered multi-source cooldowns.",
        },
    ])
    sci_evidence = [
        {
            "point_index": 0,
            "segment_id": sci_segments[0]["id"],
            "quote": "rolling buffers and local speech recognition without archiving all-day video.",
            "start": sci_segments[0]["start"],
            "end": sci_segments[0]["end"],
            "part_id": "main",
            "media_start": sci_segments[0]["start"],
            "media_end": sci_segments[0]["end"],
        },
        {
            "point_index": 1,
            "segment_id": sci_segments[1]["id"],
            "quote": "captures surrounding evidence clips and keyframe snapshots within a daily alert budget.",
            "start": sci_segments[1]["start"],
            "end": sci_segments[1]["end"],
            "part_id": "main",
            "media_start": sci_segments[1]["start"],
            "media_end": sci_segments[1]["end"],
        },
        {
            "point_index": 2,
            "segment_id": sci_segments[2]["id"],
            "quote": "45-second FFmpeg stall watchdog and tiered multi-source cooldowns.",
            "start": sci_segments[2]["start"],
            "end": sci_segments[2]["end"],
            "part_id": "main",
            "media_start": sci_segments[2]["start"],
            "media_end": sci_segments[2]["end"],
        },
    ]
    sci_key_points = [
        "Rolling buffers plus local ASR monitor multiple live streams without storing full-day recordings.",
        "Custom term matches save before/after evidence clips and snapshots with daily budget controls.",
        "A 45-second stall watchdog and tiered source cooldowns keep LAN capture reliable unattended.",
    ]
    sci_summary = {
        "_id": SUM_SCI_ID,
        "recording_id": REC_SCI_ID,
        "transcript_id": TR_SCI_ID,
        "program_title": "Science Briefing: Edge Live Speech Monitoring & Failover",
        "channel_id": "DEMO-SCI",
        "start_time": now - timedelta(hours=4),
        "summary_text": "Introduces rolling-buffer keyword watching across live feeds: hits automatically preserve evidence video clips and snapshots while a 45-second stall watchdog and tiered cooldowns maintain reliability inside a trusted private LAN.",
        "key_points": sci_key_points,
        "entities": ["AI Agent", "Whisper", "FFmpeg", "Live Watch"],
        "follow_up": "Open Live Watch to inspect matched evidence clips and keyframe snapshots.",
        "evidence": sci_evidence,
        "unlocated_points": [],
        "chapters": topic_chapters({"key_points": sci_key_points, "evidence": sci_evidence}, sci_segments),
        "transcript_revision": 1,
        "incomplete": False,
        "pushed": True,
        "ready_for_push": True,
        "push_processed": True,
        "outdated": False,
        "llm_provider": "mock",
        "llm_model": "demo-synthetic-v1",
        "llm_usage": {
            "calls": 1,
            "prompt_tokens": 1420,
            "cached_prompt_tokens": 0,
            "completion_tokens": 360,
            "reasoning_tokens": 0,
            "total_tokens": 1780,
        },
        "created_at": now - timedelta(hours=3, minutes=40),
        "demo": DEMO_TAG,
    }

    recordings = [
        {
            "_id": REC_TECH_ID,
            "channel_id": "DEMO-TECH",
            "program_title": "Open Source Tech Summit 2026: Low-Power NAS AI DVR",
            "start_time": now - timedelta(hours=2),
            "scheduled_start": now - timedelta(hours=2),
            "scheduled_end": now - timedelta(hours=1, minutes=30),
            "status": "summarized",
            "asr_state": "done",
            "summary_state": "done",
            "encode_status": "done",
            "encode_backend": "vaapi_full",
            "media_state": "available",
            "file_path": media["rec_tech"],
            "size_bytes": 518_300_000,
            "original_size_bytes": 2_710_000_000,
            "encoded_size_bytes": 518_300_000,
            "duration_sec": 36.0,
            "source_id": _stable_source_id("tech-primary"),
            "completed_at": now - timedelta(hours=1, minutes=50),
            "asr_completed_at": now - timedelta(hours=1, minutes=45),
            "summary_completed_at": now - timedelta(hours=1, minutes=40),
            "encoded_at": now - timedelta(hours=1, minutes=35),
            "created_at": now - timedelta(hours=2),
            "demo": DEMO_TAG,
        },
        {
            "_id": REC_SCI_ID,
            "channel_id": "DEMO-SCI",
            "program_title": "Science Briefing: Edge Live Speech Monitoring & Failover",
            "start_time": now - timedelta(hours=4),
            "scheduled_start": now - timedelta(hours=4),
            "scheduled_end": now - timedelta(hours=3, minutes=30),
            "status": "summarized",
            "asr_state": "done",
            "summary_state": "done",
            "encode_status": "pending",
            "media_state": "available",
            "file_path": media["rec_sci"],
            "size_bytes": 842_000_000,
            "duration_sec": 30.0,
            "source_id": _stable_source_id("sci-primary"),
            "completed_at": now - timedelta(hours=3, minutes=50),
            "asr_completed_at": now - timedelta(hours=3, minutes=45),
            "summary_completed_at": now - timedelta(hours=3, minutes=40),
            "created_at": now - timedelta(hours=4),
            "demo": DEMO_TAG,
        },
        {
            "_id": REC_CAMPUS_ID,
            "channel_id": "DEMO-CAMPUS",
            "program_title": "Campus Lecture: Self-Hosted Container Media Pipelines",
            "start_time": now + timedelta(hours=1),
            "scheduled_start": now + timedelta(hours=1),
            "scheduled_end": now + timedelta(hours=2),
            "status": "queued",
            "source_id": _stable_source_id("campus-primary"),
            "created_at": now - timedelta(minutes=20),
            "demo": DEMO_TAG,
        },
    ]

    transcripts = [
        {
            "_id": TR_TECH_ID,
            "recording_id": REC_TECH_ID,
            "channel_id": "DEMO-TECH",
            "language": "en",
            "revision": 1,
            "segments": tech_segments,
            "full_text": "\n".join(s["text"] for s in tech_segments),
            "created_at": now - timedelta(hours=1, minutes=45),
            "demo": DEMO_TAG,
        },
        {
            "_id": TR_SCI_ID,
            "recording_id": REC_SCI_ID,
            "channel_id": "DEMO-SCI",
            "language": "en",
            "revision": 1,
            "segments": sci_segments,
            "full_text": "\n".join(s["text"] for s in sci_segments),
            "created_at": now - timedelta(hours=3, minutes=45),
            "demo": DEMO_TAG,
        },
    ]

    watch_terms = [
        {"_id": WATCH_TERM_OPENVINO_ID, "name": "OpenVINO", "channel_id": None, "aliases": ["Intel OpenVINO"], "demo": DEMO_TAG},
        {"_id": WATCH_TERM_VAAPI_ID, "name": "VAAPI", "channel_id": None, "aliases": ["Intel VAAPI"], "demo": DEMO_TAG},
        {"_id": WATCH_TERM_AGENT_ID, "name": "AI Agent", "channel_id": None, "aliases": ["local agent"], "demo": DEMO_TAG},
    ]
    watch_rules = [
        {
            "_id": WATCH_RULE_TECH_ID,
            "name": "Open Hardware & iGPU Watch",
            "channel_id": "DEMO-TECH",
            "enabled": True,
            "language": "en",
            "keywords": ["OpenVINO", "VAAPI", "Kubernetes"],
            "term_ids": [WATCH_TERM_OPENVINO_ID, WATCH_TERM_VAAPI_ID],
            "exclude": [],
            "time_rule": {"kind": "daily", "time": "08:00-23:00", "timezone": "UTC", "weekdays": [0, 1, 2, 3, 4, 5, 6]},
            "notify": True,
            "daily_limit": 20,
            "llm_triage": True,
            "filter_noise": True,
            "auto_catchup": "relevant_only",
            "match_since": now - timedelta(hours=6),
            "updated_at": now - timedelta(hours=1),
            "demo": DEMO_TAG,
        },
        {
            "_id": WATCH_RULE_SCI_ID,
            "name": "Edge AI & Speech Updates",
            "channel_id": "DEMO-SCI",
            "enabled": True,
            "language": "en",
            "keywords": ["AI Agent", "Whisper"],
            "term_ids": [WATCH_TERM_AGENT_ID],
            "exclude": [],
            "time_rule": {"kind": "daily", "time": "09:00-22:00", "timezone": "UTC", "weekdays": [0, 1, 2, 3, 4, 5, 6]},
            "notify": True,
            "daily_limit": 20,
            "llm_triage": True,
            "filter_noise": True,
            "auto_catchup": "relevant_only",
            "match_since": now - timedelta(hours=6),
            "updated_at": now - timedelta(hours=1),
            "demo": DEMO_TAG,
        },
    ]
    watch_runtime = [
        {
            "_id": "capture",
            "state": "independent",
            "channel_id": "DEMO-TECH",
            "channels": [
                {"channel_id": "DEMO-TECH", "state": "independent"},
                {"channel_id": "DEMO-SCI", "state": "independent"},
            ],
            "updated_at": now,
            "lease_until": now + timedelta(hours=12),
            "demo": DEMO_TAG,
        },
    ]
    watch_coverage = [
        {
            "_id": ObjectId("69d000000000000000000701"),
            "channel_id": "DEMO-TECH",
            "state": "independent",
            "start_at": now - timedelta(hours=4),
            "through": now,
            "demo": DEMO_TAG,
        },
        {
            "_id": ObjectId("69d000000000000000000702"),
            "channel_id": "DEMO-SCI",
            "state": "independent",
            "start_at": now - timedelta(hours=3, minutes=30),
            "through": now,
            "demo": DEMO_TAG,
        },
    ]
    watch_events = [
        {
            "_id": WATCH_EVT_1_ID,
            "rule_id": WATCH_RULE_TECH_ID,
            "channel_id": "DEMO-TECH",
            "term": "OpenVINO",
            "text": "With Intel OpenVINO iGPU acceleration enabled, Whisper transcription drops roughly 49% in latency and processes a 118-minute capture inside a 3 GiB RAM cap without OOM.",
            "first_at": now - timedelta(minutes=24),
            "last_at": now - timedelta(minutes=23, seconds=45),
            "source": "independent",
            "review_state": "confirmed",
            "notification_state": "sent",
            "notification_reason": None,
            "epg_program": {
                "title": "Open Source Tech Summit 2026: Low-Power NAS AI DVR",
                "start_time": now - timedelta(minutes=36),
                "end_time": now - timedelta(minutes=6),
            },
            "context_text": (
                "[18:57:58] Today we compare CPU-only SenseVoiceSmall INT8 against Intel iGPU transcription on an N305 NAS.\n"
                "[18:58:24] With Intel OpenVINO iGPU acceleration enabled, Whisper transcription drops roughly 49% in latency and processes a 118-minute capture inside a 3 GiB RAM cap without OOM.\n"
                "[18:59:02] Without an iGPU, SenseVoiceSmall runs at 15x-23x real-time using ~520 MiB RAM while leaving hardware encoders free."
            ),
            "triage": {
                "state": "done",
                "is_relevant": True,
                "category": "Hardware Benchmark",
                "headline": "N305 reaches -49% OpenVINO ASR latency with dual SenseVoice 15x-23x CPU option",
                "brief_points": [
                    "Intel OpenVINO finishes a 118-minute capture in ~15 min within a 3 GiB cap.",
                    "SenseVoiceSmall INT8 runs CPU-only at 15x-23x real-time (~520 MiB RAM).",
                ],
                "reason": "Direct low-power NAS ASR benchmark match; retained as flash brief.",
                "at": now - timedelta(minutes=22),
            },
            "enrichment": {
                "state": "done",
                "ready_at": now - timedelta(minutes=22, seconds=30),
                "done_at": now - timedelta(minutes=22),
            },
            "evidence": {
                "state": "available",
                "start_at": now - timedelta(minutes=24, seconds=8),
                "end_at": now - timedelta(minutes=23, seconds=50),
                "partial": False,
                "expires_at": now + timedelta(days=7),
                "bytes": 1_820_000,
                "clip": {"relative_path": media["watch_clip_1"]},
                "screenshots": [
                    {"id": "shot-1", "offset": 6.0, "relative_path": media["shot_1a"]},
                    {"id": "shot-2", "offset": 12.0, "relative_path": media["shot_1b"]},
                ],
            },
            "demo": DEMO_TAG,
        },
        {
            "_id": WATCH_EVT_2_ID,
            "rule_id": WATCH_RULE_TECH_ID,
            "channel_id": "DEMO-TECH",
            "term": "VAAPI",
            "text": "Intel VAAPI hardware encoding achieves 19.3x real-time on N305 with under 1 CPU core used during the 01:00-06:30 overnight window.",
            "first_at": now - timedelta(minutes=52),
            "last_at": now - timedelta(minutes=51, seconds=48),
            "source": "independent",
            "review_state": "confirmed",
            "notification_state": "sent",
            "notification_reason": None,
            "epg_program": {
                "title": "Edge Compute & Hardware Encoding Workshop",
                "start_time": now - timedelta(minutes=65),
                "end_time": now - timedelta(minutes=35),
            },
            "triage": {
                "state": "done",
                "is_relevant": True,
                "category": "Overnight Transcode",
                "headline": "Intel VAAPI encodes at 19.3x overnight, reclaiming ~151 GiB of raw TS",
                "brief_points": [
                    "vaapi_full uses under 1 CPU core with vaapi_full -> vaapi_swdec -> cpu fallback.",
                    "Opt-in lifecycle purge reclaims large videos while keeping transcripts forever.",
                ],
                "reason": "Direct VAAPI throughput and storage lifecycle match; retained.",
                "at": now - timedelta(minutes=50),
            },
            "enrichment": {
                "state": "done",
                "ready_at": now - timedelta(minutes=50, seconds=30),
                "done_at": now - timedelta(minutes=50),
            },
            "evidence": {
                "state": "available",
                "start_at": now - timedelta(minutes=52, seconds=6),
                "end_at": now - timedelta(minutes=51, seconds=50),
                "partial": False,
                "expires_at": now + timedelta(days=7),
                "bytes": 1_540_000,
                "clip": {"relative_path": media["watch_clip_2"]},
                "screenshots": [
                    {"id": "shot-1", "offset": 5.0, "relative_path": media["shot_2a"]},
                ],
            },
            "demo": DEMO_TAG,
        },
        {
            "_id": WATCH_EVT_3_ID,
            "rule_id": WATCH_RULE_SCI_ID,
            "channel_id": "DEMO-SCI",
            "term": "AI Agent",
            "text": "Using four lightweight core extension hooks, a personal NAS can mount a local AI Agent and RAG service without forking upstream.",
            "first_at": now - timedelta(hours=1, minutes=35),
            "last_at": now - timedelta(hours=1, minutes=34, seconds=46),
            "source": "independent",
            "review_state": "confirmed",
            "notification_state": "sent",
            "notification_reason": None,
            "evidence": {
                "state": "available",
                "start_at": now - timedelta(hours=1, minutes=35, seconds=7),
                "end_at": now - timedelta(hours=1, minutes=34, seconds=51),
                "partial": False,
                "expires_at": now + timedelta(days=7),
                "bytes": 1_480_000,
                "clip": {"relative_path": media["watch_clip_3"]},
                "screenshots": [
                    {"id": "shot-1", "offset": 7.0, "relative_path": media["shot_3a"]},
                ],
            },
            "demo": DEMO_TAG,
        },
    ]

    subscriptions = [
        {
            "_id": SUB_TECH_ID,
            "name": "Open Source Tech Summit (auto-record)",
            "channel_id": "DEMO-TECH",
            "match_type": "keyword",
            "keyword": "Tech Summit",
            "enabled": True,
            "auto_bookmark": True,
            "created_at": now - timedelta(days=2),
            "demo": DEMO_TAG,
        },
        {
            "_id": SUB_SCI_ID,
            "name": "Evening Science Briefing (no-EPG schedule)",
            "channel_id": "DEMO-SCI",
            "match_type": "channel_schedule",
            "time_rule": {
                "weekdays": [0, 1, 2, 3, 4],
                "time": "20:00",
                "duration_sec": 1800,
                "timezone": "UTC",
            },
            "enabled": True,
            "created_at": now - timedelta(days=1),
            "demo": DEMO_TAG,
        },
    ]
    epg_programs = [
        {
            "_id": ObjectId("69d000000000000000000801"),
            "channel_id": "DEMO-TECH",
            "title": "Open Source Tech Summit 2026: Low-Power NAS AI DVR",
            "start_time": now - timedelta(hours=2),
            "end_time": now - timedelta(hours=1, minutes=30),
            "description": "Royalty-free synthetic demo stream showcasing traceable AI digests.",
            "demo": DEMO_TAG,
        },
        {
            "_id": ObjectId("69d000000000000000000802"),
            "channel_id": "DEMO-TECH",
            "title": "Containerized Edge Media Pipelines Workshop",
            "start_time": now + timedelta(hours=2),
            "end_time": now + timedelta(hours=3),
            "description": "Demonstrates EPG scheduling and multi-source health cooldowns.",
            "demo": DEMO_TAG,
        },
        {
            "_id": ObjectId("69d000000000000000000803"),
            "channel_id": "DEMO-CAMPUS",
            "title": "Campus Lecture: Self-Hosted Container Media Pipelines",
            "start_time": now + timedelta(hours=1),
            "end_time": now + timedelta(hours=2),
            "description": "Synthetic royalty-free lecture feed.",
            "demo": DEMO_TAG,
        },
    ]
    push_events = [
        {
            "_id": ObjectId("69d000000000000000000901"),
            "summary_id": SUM_TECH_ID,
            "recording_id": REC_TECH_ID,
            "provider": "email (demo)",
            "status": "delivered",
            "updated_at": now - timedelta(hours=1, minutes=39),
            "demo": DEMO_TAG,
        },
        {
            "_id": ObjectId("69d000000000000000000902"),
            "summary_id": SUM_SCI_ID,
            "recording_id": REC_SCI_ID,
            "provider": "email (demo)",
            "status": "delivered",
            "updated_at": now - timedelta(hours=3, minutes=39),
            "demo": DEMO_TAG,
        },
    ]
    bookmarks = [
        {
            "_id": ObjectId("69d000000000000000000a01"),
            "user": "default",
            "item_type": "summary",
            "item_id": SUM_TECH_ID,
            "note": "Demo bookmark: click any quote to jump to the exact video second",
            "created_at": now - timedelta(hours=1, minutes=38),
            "demo": DEMO_TAG,
        },
    ]
    settings = [
        {
            "key": "recording_encode",
            "value": {
                "enabled": True,
                "backend": "auto",
                "schedule_enabled": True,
                "schedule_start": "01:00",
                "schedule_end": "06:30",
                "cpu_threads": 2,
                "nice": 15,
                "skip_if_larger": True,
                "keep_original": False,
                "height": 720,
                "crf": 26,
                "preset": "veryfast",
            },
            "demo": DEMO_TAG,
            "updated_at": now,
        },
        {
            "key": "watch_storage",
            "value": {
                "max_concurrent_channels": 3,
                "retention_days": 7,
                "cache_limit_gb": 4.0,
                "evidence_limit_gb": 2.0,
            },
            "demo": DEMO_TAG,
            "updated_at": now,
        },
    ]
    return {
        "channels": channels,
        "sources": sources,
        "recordings": recordings,
        "transcripts": transcripts,
        "summaries": [tech_summary, sci_summary],
        "watch_terms": watch_terms,
        "watch_rules": watch_rules,
        "watch_runtime": watch_runtime,
        "watch_coverage": watch_coverage,
        "watch_events": watch_events,
        "subscriptions": subscriptions,
        "epg_programs": epg_programs,
        "push_events": push_events,
        "bookmarks": bookmarks,
        "settings": settings,
    }


def build_demo_dataset(
    *,
    now: datetime | None = None,
    stream_base_url: str = "http://demo-streams:8099",
    media_paths: dict[str, str] | None = None,
    locale: str = "zh-CN",
) -> dict[str, list[dict[str, Any]]]:
    """Build deterministic, 100% synthetic demo documents matching live schemas."""
    now = now or datetime.now(UTC)
    base = stream_base_url.rstrip("/")
    media = media_paths or {
        "rec_tech": "/data/recordings/DEMO-TECH/demo-tech-summit-2026.mp4",
        "rec_sci": "/data/recordings/DEMO-SCI/demo-science-brief-2026.mp4",
        "watch_clip_1": "evidence/demo-hit-openvino.mp4",
        "watch_clip_2": "evidence/demo-hit-vaapi.mp4",
        "watch_clip_3": "evidence/demo-hit-agent.mp4",
        "shot_1a": "evidence/demo-hit-openvino-1.jpg",
        "shot_1b": "evidence/demo-hit-openvino-2.jpg",
        "shot_2a": "evidence/demo-hit-vaapi-1.jpg",
        "shot_3a": "evidence/demo-hit-agent-1.jpg",
    }
    if _normalize_demo_locale(locale) == "en":
        return _build_demo_dataset_en(now=now, base=base, media=media)

    # 1. Channels (3 neutral virtual channels)
    channels = [
        {
            "channel_id": "DEMO-TECH",
            "name": "Demo Tech Live",
            "category": "地方与其他",
            "enabled": True,
            "m3u_url": f"{base}/demo-tech-live/index.m3u8",
            "source_policy": "auto",
            "preferred_source_id": _stable_source_id("tech-primary"),
            "active_source_id": _stable_source_id("tech-primary"),
            "catchup": {"enabled": True, "mode": "append", "days": 7, "health": "ok"},
            "demo": DEMO_TAG,
            "updated_at": now,
        },
        {
            "channel_id": "DEMO-SCI",
            "name": "Demo Science Briefing",
            "category": "地方与其他",
            "enabled": True,
            "m3u_url": f"{base}/demo-science-brief/index.m3u8",
            "source_policy": "locked_primary",
            "preferred_source_id": _stable_source_id("sci-primary"),
            "active_source_id": _stable_source_id("sci-primary"),
            "demo": DEMO_TAG,
            "updated_at": now,
        },
        {
            "channel_id": "DEMO-CAMPUS",
            "name": "Demo Campus Lecture",
            "category": "地方与其他",
            "enabled": True,
            "m3u_url": f"{base}/demo-campus-lecture/index.m3u8",
            "source_policy": "auto",
            "preferred_source_id": _stable_source_id("campus-primary"),
            "active_source_id": _stable_source_id("campus-primary"),
            "demo": DEMO_TAG,
            "updated_at": now,
        },
    ]

    # 2. Multi-source candidates (health scores, failover, tiered cooldown)
    def _src(
        key: str,
        channel_id: str,
        url: str,
        label: str,
        *,
        priority: int,
        locked: bool,
        preferred: bool,
        current: bool,
        score: int,
        attempts: int,
        width: int = 1280,
        height: int = 720,
        bitrate_kbps: int = 2400,
        last_error: str | None = None,
        cooldown_minutes: int | None = None,
    ) -> dict[str, Any]:
        doc = make_source(
            channel_id=channel_id,
            url=url,
            label=label,
            origin="custom",
            kind="m3u",
            provider="demo-synthetic",
            priority=priority,
            locked=locked,
            enabled=True,
        )
        doc["source_id"] = _stable_source_id(key)
        doc["preferred"] = preferred
        doc["current"] = current
        doc["last_ok_at"] = now - timedelta(minutes=3) if not last_error else now - timedelta(hours=3)
        doc["last_error"] = last_error
        doc["quality"] = {
            "ok": not bool(last_error),
            "width": width,
            "height": height,
            "fps": 25.0,
            "codec": "h264",
            "bitrate_kbps": bitrate_kbps,
            "score": score,
            "measured_at": now - timedelta(minutes=5),
        }
        doc["recording_health"] = {
            "score": score,
            "attempts": attempts,
            "successes": max(0, round(attempts * score / 100.0)),
            "updated_at": now - timedelta(minutes=12),
        }
        if cooldown_minutes is not None:
            doc["early_exit_cooldown_until"] = now + timedelta(minutes=cooldown_minutes)
            doc["fail_count"] = 2
            doc["last_fail_at"] = now - timedelta(minutes=18)
        doc["demo"] = DEMO_TAG
        return doc

    sources = [
        _src(
            "tech-primary",
            "DEMO-TECH",
            f"{base}/demo-tech-live/index.m3u8",
            "主线路 · 本地合成 HLS (720p)",
            priority=0,
            locked=False,
            preferred=True,
            current=True,
            score=98,
            attempts=24,
            bitrate_kbps=2600,
        ),
        _src(
            "tech-backup",
            "DEMO-TECH",
            f"{base}/demo-tech-live/index.m3u8?line=backup",
            "备用线路 · 模拟容灾切源",
            priority=1,
            locked=False,
            preferred=False,
            current=False,
            score=62,
            attempts=8,
            bitrate_kbps=1800,
            last_error="stream stalled > 45s (synthetic failover simulation)",
            cooldown_minutes=95,
        ),
        _src(
            "sci-primary",
            "DEMO-SCI",
            f"{base}/demo-science-brief/index.m3u8",
            "首选锁定 · 合成科教流 (720p)",
            priority=0,
            locked=True,
            preferred=True,
            current=True,
            score=96,
            attempts=18,
            bitrate_kbps=2200,
        ),
        _src(
            "sci-backup",
            "DEMO-SCI",
            f"{base}/demo-science-brief/index.m3u8?line=backup",
            "备用线路 · 合成冗余源",
            priority=1,
            locked=False,
            preferred=False,
            current=False,
            score=89,
            attempts=10,
            bitrate_kbps=2000,
        ),
        _src(
            "campus-primary",
            "DEMO-CAMPUS",
            f"{base}/demo-campus-lecture/index.m3u8",
            "主线路 · 校园公开课测试流",
            priority=0,
            locked=False,
            preferred=True,
            current=True,
            score=94,
            attempts=14,
            bitrate_kbps=2100,
        ),
        _src(
            "campus-backup",
            "DEMO-CAMPUS",
            f"{base}/demo-campus-lecture/index.m3u8?line=backup",
            "备用线路 · 低码率备份",
            priority=1,
            locked=False,
            preferred=False,
            current=False,
            score=82,
            attempts=6,
            bitrate_kbps=1200,
        ),
    ]

    # 3. Recordings + Transcripts + Traceable Summaries (with verbatim evidence.quote)
    tech_segments = identify([
        {
            "start": 2.0,
            "end": 10.5,
            "text": "欢迎来到 2026 开源 NAS 技术峰会，今天我们重点演示低功耗 Intel N305 上的本地 AI 录播与语音转写流水线。",
        },
        {
            "start": 11.0,
            "end": 19.5,
            "text": "在启用 Intel OpenVINO 核显加速后，Whisper 语音转写耗时降低约 49%，118 分钟长录像可在 3 GiB 内存上限内约 15 分钟完成且零 OOM。",
        },
        {
            "start": 20.0,
            "end": 28.0,
            "text": "录像压制方面，Intel VAAPI 核显硬编实测达到 19.3 倍速，配合凌晨 01:00 到 06:30 空闲窗口集中转码并自动回收原始 TS 文件，可大幅释放 NAS 硬盘空间。",
        },
        {
            "start": 28.5,
            "end": 35.0,
            "text": "最后，通过公开核心的 4 类轻量扩展挂点，开发者可以在不分叉主干代码的前提下按需挂载本地知识库问答或自定义通知机器人。",
        },
    ])

    tech_evidence = [
        {
            "point_index": 0,
            "segment_id": tech_segments[1]["id"],
            "quote": "在启用 Intel OpenVINO 核显加速后，Whisper 语音转写耗时降低约 49%，118 分钟长录像可在 3 GiB 内存上限内约 15 分钟完成且零 OOM。",
            "start": tech_segments[1]["start"],
            "end": tech_segments[1]["end"],
            "part_id": "main",
            "media_start": tech_segments[1]["start"],
            "media_end": tech_segments[1]["end"],
        },
        {
            "point_index": 1,
            "segment_id": tech_segments[2]["id"],
            "quote": "Intel VAAPI 核显硬编实测达到 19.3 倍速，配合凌晨 01:00 到 06:30 空闲窗口集中转码并自动回收原始 TS 文件",
            "start": tech_segments[2]["start"],
            "end": tech_segments[2]["end"],
            "part_id": "main",
            "media_start": tech_segments[2]["start"],
            "media_end": tech_segments[2]["end"],
        },
        {
            "point_index": 2,
            "segment_id": tech_segments[3]["id"],
            "quote": "通过公开核心的 4 类轻量扩展挂点，开发者可以在不分叉主干代码的前提下按需挂载本地知识库问答或自定义通知机器人。",
            "start": tech_segments[3]["start"],
            "end": tech_segments[3]["end"],
            "part_id": "main",
            "media_start": tech_segments[3]["start"],
            "media_end": tech_segments[3]["end"],
        },
    ]

    tech_key_points = [
        "纯 CPU SenseVoiceSmall INT8 实测 15×–23×（约 520 MiB RAM），也可切 Intel OpenVINO 核显转写（-49% 耗时、3 GiB 零 OOM）。",
        "Intel VAAPI 核显硬编实测 19.3 倍速，配合凌晨 01:00–06:30 窗口压制与默认关闭的「永留知识」瘦身策略。",
        "公开核心内置 4 类轻量扩展挂点与标准 HTTP 契约，无需分叉主干即可叠加本地 RAG 或外部助手微服务。",
    ]
    tech_seg_by_id = {seg["id"]: seg for seg in tech_segments}
    tech_chapters = normalize_chapters(
        [
            {
                "title": "N305 自托管录播架构",
                "summary": "介绍低功耗 Intel N305 上的本地 AI 录播、0.31s .ts 秒开与 7 天回看底座。",
                "segment_id": tech_segments[0]["id"],
            },
            {
                "title": "OpenVINO 与双引擎 ASR",
                "summary": "OpenVINO 核显转写提速 49%，118 分钟录像在 3 GiB 内存上限内零 OOM 完成。",
                "segment_id": tech_segments[1]["id"],
            },
            {
                "title": "19.3× VAAPI 凌晨压制",
                "summary": "Intel VAAPI 硬编 19.3 倍速配合凌晨 01:00–06:30 空闲窗口安全回收原始 TS。",
                "segment_id": tech_segments[2]["id"],
            },
            {
                "title": "四类扩展挂点零分叉定制",
                "summary": "通过 4 类扩展挂点与 HTTP 契约叠加本地知识库、通知机器人或外部微服务。",
                "segment_id": tech_segments[3]["id"],
            },
        ],
        tech_seg_by_id,
    )
    tech_summary = {
        "_id": SUM_TECH_ID,
        "recording_id": REC_TECH_ID,
        "transcript_id": TR_TECH_ID,
        "program_title": "开源技术峰会 2026：低功耗 NAS 本地 AI 录播实践",
        "channel_id": "DEMO-TECH",
        "start_time": now - timedelta(hours=2),
        "summary_text": "本期演示聚焦低功耗 Intel N305 NAS 上的自托管 AI 直播录播方案：OpenVINO 核显转写提速约 49% 且 3 GiB 内存零 OOM（并可选纯 CPU 15×–23× SenseVoiceSmall 引擎），VAAPI 硬编达 19.3 倍速并支持凌晨窗口压制与原文件回收，同时通过 4 类扩展挂点支持无分叉二次开发。",
        "key_points": tech_key_points,
        "entities": ["Intel N305", "SenseVoiceSmall", "OpenVINO", "VAAPI", "IPTVPilot"],
        "follow_up": "点击下方多动作实体芯片可一键联动摘要检索、7 天节目单回放或实时关注规则。",
        "evidence": tech_evidence,
        "unlocated_points": [],
        "chapters": tech_chapters,
        "transcript_revision": 1,
        "incomplete": False,
        "pushed": True,
        "ready_for_push": True,
        "push_processed": True,
        "outdated": False,
        "llm_provider": "mock",
        "llm_model": "demo-synthetic-v1",
        "llm_usage": {
            "calls": 1,
            "prompt_tokens": 1840,
            "cached_prompt_tokens": 0,
            "completion_tokens": 486,
            "reasoning_tokens": 0,
            "total_tokens": 2326,
        },
        "created_at": now - timedelta(hours=1, minutes=40),
        "demo": DEMO_TAG,
    }

    sci_segments = identify([
        {
            "start": 1.5,
            "end": 10.0,
            "text": "本期科学简报关注多路直播流的实时关键词关注机制，通过滚动缓存与本地语音识别，无需保存全天原始录像即可秒级捕捉关键话题。",
        },
        {
            "start": 10.5,
            "end": 19.5,
            "text": "当转写内容命中自定义词表如 AI Agent 或 Whisper 时，系统自动截留命中前后的证据视频片段与关键帧截图，并按每日预算合并提醒。",
        },
        {
            "start": 20.0,
            "end": 28.5,
            "text": "所有媒体与转写均保留在可信局域网内，结合 45 秒 FFmpeg 停滞看门狗与多源健康冷却，实现无人值守的长期稳定运行。",
        },
    ])

    sci_evidence = [
        {
            "point_index": 0,
            "segment_id": sci_segments[0]["id"],
            "quote": "通过滚动缓存与本地语音识别，无需保存全天原始录像即可秒级捕捉关键话题。",
            "start": sci_segments[0]["start"],
            "end": sci_segments[0]["end"],
            "part_id": "main",
            "media_start": sci_segments[0]["start"],
            "media_end": sci_segments[0]["end"],
        },
        {
            "point_index": 1,
            "segment_id": sci_segments[1]["id"],
            "quote": "当转写内容命中自定义词表如 AI Agent 或 Whisper 时，系统自动截留命中前后的证据视频片段与关键帧截图",
            "start": sci_segments[1]["start"],
            "end": sci_segments[1]["end"],
            "part_id": "main",
            "media_start": sci_segments[1]["start"],
            "media_end": sci_segments[1]["end"],
        },
        {
            "point_index": 2,
            "segment_id": sci_segments[2]["id"],
            "quote": "结合 45 秒 FFmpeg 停滞看门狗与多源健康冷却，实现无人值守的长期稳定运行。",
            "start": sci_segments[2]["start"],
            "end": sci_segments[2]["end"],
            "part_id": "main",
            "media_start": sci_segments[2]["start"],
            "media_end": sci_segments[2]["end"],
        },
    ]
    sci_key_points = [
        "滚动缓存 + 本地实时转写支持多路直播流轻量化监测，无需录制全天原片。",
        "命中自定义词表（如 AI Agent / Whisper）后自动保存前后证据视频与关键帧截图。",
        "45 秒停滞看门狗与多源阶梯冷却保障内网长期无人值守稳定运行。",
    ]
    sci_summary = {
        "_id": SUM_SCI_ID,
        "recording_id": REC_SCI_ID,
        "transcript_id": TR_SCI_ID,
        "program_title": "科学简报：边缘端实时语音监测与容灾录播架构",
        "channel_id": "DEMO-SCI",
        "start_time": now - timedelta(hours=4),
        "summary_text": "本期节目介绍了基于滚动缓存的轻量化多路实时关注机制：命中自定义词表后自动留存前后证据片段与关键帧截图，并结合 45 秒停滞看门狗与多源健康度冷却确保可信局域网长期稳定运行。",
        "key_points": sci_key_points,
        "entities": ["AI Agent", "Whisper", "FFmpeg", "Live Watch"],
        "follow_up": "可在「实时关注」页查看已命中的证据视频片段与关键帧截图。",
        "evidence": sci_evidence,
        "unlocated_points": [],
        "chapters": topic_chapters({"key_points": sci_key_points, "evidence": sci_evidence}, sci_segments),
        "transcript_revision": 1,
        "incomplete": False,
        "pushed": True,
        "ready_for_push": True,
        "push_processed": True,
        "outdated": False,
        "llm_provider": "mock",
        "llm_model": "demo-synthetic-v1",
        "llm_usage": {
            "calls": 1,
            "prompt_tokens": 1420,
            "cached_prompt_tokens": 0,
            "completion_tokens": 360,
            "reasoning_tokens": 0,
            "total_tokens": 1780,
        },
        "created_at": now - timedelta(hours=3, minutes=40),
        "demo": DEMO_TAG,
    }

    recordings = [
        {
            "_id": REC_TECH_ID,
            "channel_id": "DEMO-TECH",
            "program_title": "开源技术峰会 2026：低功耗 NAS 本地 AI 录播实践",
            "start_time": now - timedelta(hours=2),
            "scheduled_start": now - timedelta(hours=2),
            "scheduled_end": now - timedelta(hours=1, minutes=30),
            "status": "summarized",
            "asr_state": "done",
            "summary_state": "done",
            "encode_status": "done",
            "encode_backend": "vaapi_full",
            "media_state": "available",
            "file_path": media["rec_tech"],
            "size_bytes": 518_300_000,
            "original_size_bytes": 2_710_000_000,
            "encoded_size_bytes": 518_300_000,
            "duration_sec": 36.0,
            "source_id": _stable_source_id("tech-primary"),
            "completed_at": now - timedelta(hours=1, minutes=50),
            "asr_completed_at": now - timedelta(hours=1, minutes=45),
            "summary_completed_at": now - timedelta(hours=1, minutes=40),
            "encoded_at": now - timedelta(hours=1, minutes=35),
            "created_at": now - timedelta(hours=2),
            "demo": DEMO_TAG,
        },
        {
            "_id": REC_SCI_ID,
            "channel_id": "DEMO-SCI",
            "program_title": "科学简报：边缘端实时语音监测与容灾录播架构",
            "start_time": now - timedelta(hours=4),
            "scheduled_start": now - timedelta(hours=4),
            "scheduled_end": now - timedelta(hours=3, minutes=30),
            "status": "summarized",
            "asr_state": "done",
            "summary_state": "done",
            "encode_status": "pending",
            "media_state": "available",
            "file_path": media["rec_sci"],
            "size_bytes": 842_000_000,
            "duration_sec": 30.0,
            "source_id": _stable_source_id("sci-primary"),
            "completed_at": now - timedelta(hours=3, minutes=50),
            "asr_completed_at": now - timedelta(hours=3, minutes=45),
            "summary_completed_at": now - timedelta(hours=3, minutes=40),
            "created_at": now - timedelta(hours=4),
            "demo": DEMO_TAG,
        },
        {
            "_id": REC_CAMPUS_ID,
            "channel_id": "DEMO-CAMPUS",
            "program_title": "校园公开课：自托管容器网络与媒体流水线设计",
            "start_time": now + timedelta(hours=1),
            "scheduled_start": now + timedelta(hours=1),
            "scheduled_end": now + timedelta(hours=2),
            "status": "queued",
            "source_id": _stable_source_id("campus-primary"),
            "created_at": now - timedelta(minutes=20),
            "demo": DEMO_TAG,
        },
    ]

    transcripts = [
        {
            "_id": TR_TECH_ID,
            "recording_id": REC_TECH_ID,
            "channel_id": "DEMO-TECH",
            "language": "zh",
            "revision": 1,
            "segments": tech_segments,
            "full_text": "\n".join(s["text"] for s in tech_segments),
            "created_at": now - timedelta(hours=1, minutes=45),
            "demo": DEMO_TAG,
        },
        {
            "_id": TR_SCI_ID,
            "recording_id": REC_SCI_ID,
            "channel_id": "DEMO-SCI",
            "language": "zh",
            "revision": 1,
            "segments": sci_segments,
            "full_text": "\n".join(s["text"] for s in sci_segments),
            "created_at": now - timedelta(hours=3, minutes=45),
            "demo": DEMO_TAG,
        },
    ]

    # 4. Live Watch terms, rules, runtime, coverage, and hit events with evidence
    watch_terms = [
        {"_id": WATCH_TERM_OPENVINO_ID, "name": "OpenVINO", "channel_id": None, "aliases": ["Intel OpenVINO"], "demo": DEMO_TAG},
        {"_id": WATCH_TERM_VAAPI_ID, "name": "VAAPI", "channel_id": None, "aliases": ["Intel VAAPI"], "demo": DEMO_TAG},
        {"_id": WATCH_TERM_AGENT_ID, "name": "AI Agent", "channel_id": None, "aliases": ["智能体"], "demo": DEMO_TAG},
    ]

    watch_rules = [
        {
            "_id": WATCH_RULE_TECH_ID,
            "name": "开源硬件与核显加速关注",
            "channel_id": "DEMO-TECH",
            "enabled": True,
            "language": "zh",
            "keywords": ["OpenVINO", "VAAPI", "Kubernetes"],
            "term_ids": [WATCH_TERM_OPENVINO_ID, WATCH_TERM_VAAPI_ID],
            "exclude": [],
            "time_rule": {"kind": "daily", "time": "08:00-23:00", "timezone": "Asia/Shanghai", "weekdays": [0, 1, 2, 3, 4, 5, 6]},
            "notify": True,
            "daily_limit": 20,
            "llm_triage": True,
            "filter_noise": True,
            "auto_catchup": "relevant_only",
            "match_since": now - timedelta(hours=6),
            "updated_at": now - timedelta(hours=1),
            "demo": DEMO_TAG,
        },
        {
            "_id": WATCH_RULE_SCI_ID,
            "name": "边缘 AI 与语音转写动态",
            "channel_id": "DEMO-SCI",
            "enabled": True,
            "language": "zh",
            "keywords": ["AI Agent", "Whisper"],
            "term_ids": [WATCH_TERM_AGENT_ID],
            "exclude": [],
            "time_rule": {"kind": "daily", "time": "09:00-22:00", "timezone": "Asia/Shanghai", "weekdays": [0, 1, 2, 3, 4, 5, 6]},
            "notify": True,
            "daily_limit": 20,
            "llm_triage": True,
            "filter_noise": True,
            "auto_catchup": "relevant_only",
            "match_since": now - timedelta(hours=6),
            "updated_at": now - timedelta(hours=1),
            "demo": DEMO_TAG,
        },
    ]

    watch_runtime = [
        {
            "_id": "capture",
            "state": "independent",
            "channel_id": "DEMO-TECH",
            "channels": [
                {"channel_id": "DEMO-TECH", "state": "independent"},
                {"channel_id": "DEMO-SCI", "state": "independent"},
            ],
            "updated_at": now,
            "lease_until": now + timedelta(hours=12),
            "demo": DEMO_TAG,
        },
    ]

    watch_coverage = [
        {
            "_id": ObjectId("69d000000000000000000701"),
            "channel_id": "DEMO-TECH",
            "state": "independent",
            "start_at": now - timedelta(hours=4),
            "through": now,
            "demo": DEMO_TAG,
        },
        {
            "_id": ObjectId("69d000000000000000000702"),
            "channel_id": "DEMO-SCI",
            "state": "independent",
            "start_at": now - timedelta(hours=3, minutes=30),
            "through": now,
            "demo": DEMO_TAG,
        },
    ]

    watch_events = [
        {
            "_id": WATCH_EVT_1_ID,
            "rule_id": WATCH_RULE_TECH_ID,
            "channel_id": "DEMO-TECH",
            "term": "OpenVINO",
            "text": "在启用 Intel OpenVINO 核显加速后，Whisper 语音转写耗时降低约 49%，118 分钟录像在 3 GiB 内存上限内零 OOM 完成。",
            "first_at": now - timedelta(minutes=24),
            "last_at": now - timedelta(minutes=23, seconds=45),
            "source": "independent",
            "review_state": "confirmed",
            "notification_state": "sent",
            "notification_reason": None,
            "epg_program": {
                "title": "开源技术峰会 2026：低功耗 NAS 本地 AI 录播实践",
                "start_time": now - timedelta(minutes=36),
                "end_time": now - timedelta(minutes=6),
            },
            "context_text": (
                "[18:57:58] 今天我们重点对比低功耗 Intel N305 NAS 上的纯 CPU SenseVoiceSmall INT8 与核显转写表现。\n"
                "[18:58:24] 在启用 Intel OpenVINO 核显加速后，Whisper 语音转写耗时降低约 49%，118 分钟录像在 3 GiB 内存上限内零 OOM 完成。\n"
                "[18:59:02] 如果没有核显，内置 SenseVoiceSmall 纯 CPU 后端也可跑出 15x-23x 实时倍速，常驻内存仅约 520 MiB，配合 19.3x VAAPI 硬编兼顾省电与吞吐。"
            ),
            "triage": {
                "state": "done",
                "is_relevant": True,
                "category": "硬件加速实测",
                "headline": "N305 实现 OpenVINO 核显转写 -49% 耗时，支持 SenseVoice 15×–23× 双引擎切换",
                "brief_points": [
                    "Intel OpenVINO 核显使 118 分钟录像在 3 GiB 内存内约 15 分钟零 OOM 完成。",
                    "内置 SenseVoiceSmall INT8 纯 CPU 达 15×–23× 实时（~520 MiB RAM），核显可专注 19.3× VAAPI 硬编。",
                ],
                "reason": "直接讨论低功耗 NAS 语音转写与内存实测，高相关保留快讯",
                "at": now - timedelta(minutes=22),
            },
            "enrichment": {
                "state": "done",
                "ready_at": now - timedelta(minutes=22, seconds=30),
                "done_at": now - timedelta(minutes=22),
            },
            "evidence": {
                "state": "available",
                "start_at": now - timedelta(minutes=24, seconds=8),
                "end_at": now - timedelta(minutes=23, seconds=50),
                "partial": False,
                "expires_at": now + timedelta(days=7),
                "bytes": 1_820_000,
                "clip": {"relative_path": media["watch_clip_1"]},
                "screenshots": [
                    {"id": "shot-1", "offset": 6.0, "relative_path": media["shot_1a"]},
                    {"id": "shot-2", "offset": 12.0, "relative_path": media["shot_1b"]},
                ],
            },
            "demo": DEMO_TAG,
        },
        {
            "_id": WATCH_EVT_2_ID,
            "rule_id": WATCH_RULE_TECH_ID,
            "channel_id": "DEMO-TECH",
            "term": "VAAPI",
            "text": "Intel VAAPI 核显硬编在 N305 上实测达到 19.3 倍速，平均 CPU 占用不到 1 核，并支持凌晨 01:00–06:30 空闲窗口压制。",
            "first_at": now - timedelta(minutes=52),
            "last_at": now - timedelta(minutes=51, seconds=48),
            "source": "independent",
            "review_state": "confirmed",
            "notification_state": "sent",
            "notification_reason": None,
            "epg_program": {
                "title": "边缘计算与硬件编码工作坊",
                "start_time": now - timedelta(minutes=65),
                "end_time": now - timedelta(minutes=35),
            },
            "triage": {
                "state": "done",
                "is_relevant": True,
                "category": "凌晨硬件压制",
                "headline": "Intel VAAPI 核显硬编实测 19.3×，凌晨窗口多段压制预计释放 ~151 GiB",
                "brief_points": [
                    "vaapi_full 平均 CPU 占用低于 1 核，支持 vaapi_full -> vaapi_swdec -> cpu 三级回退。",
                    "配合默认关闭的媒体瘦身策略，仅回收大体积视频并永久保留转写与摘要知识。",
                ],
                "reason": "明确阐述 VAAPI 压制效率与存储治理，高相关保留快讯",
                "at": now - timedelta(minutes=50),
            },
            "enrichment": {
                "state": "done",
                "ready_at": now - timedelta(minutes=50, seconds=30),
                "done_at": now - timedelta(minutes=50),
            },
            "evidence": {
                "state": "available",
                "start_at": now - timedelta(minutes=52, seconds=6),
                "end_at": now - timedelta(minutes=51, seconds=50),
                "partial": False,
                "expires_at": now + timedelta(days=7),
                "bytes": 1_540_000,
                "clip": {"relative_path": media["watch_clip_2"]},
                "screenshots": [
                    {"id": "shot-1", "offset": 5.0, "relative_path": media["shot_2a"]},
                ],
            },
            "demo": DEMO_TAG,
        },
        {
            "_id": WATCH_EVT_3_ID,
            "rule_id": WATCH_RULE_SCI_ID,
            "channel_id": "DEMO-SCI",
            "term": "AI Agent",
            "text": "借助公开核心的 4 类轻量扩展挂点，个人 NAS 可以在不分叉主干的前提下挂载本地 AI Agent 与知识库检索服务。",
            "first_at": now - timedelta(hours=1, minutes=35),
            "last_at": now - timedelta(hours=1, minutes=34, seconds=46),
            "source": "independent",
            "review_state": "confirmed",
            "notification_state": "sent",
            "notification_reason": None,
            "evidence": {
                "state": "available",
                "start_at": now - timedelta(hours=1, minutes=35, seconds=7),
                "end_at": now - timedelta(hours=1, minutes=34, seconds=51),
                "partial": False,
                "expires_at": now + timedelta(days=7),
                "bytes": 1_480_000,
                "clip": {"relative_path": media["watch_clip_3"]},
                "screenshots": [
                    {"id": "shot-1", "offset": 7.0, "relative_path": media["shot_3a"]},
                ],
            },
            "demo": DEMO_TAG,
        },
    ]

    # 5. Subscriptions, EPG programs, Push events, Bookmarks, Settings
    subscriptions = [
        {
            "_id": SUB_TECH_ID,
            "name": "开源技术峰会（自动录制）",
            "channel_id": "DEMO-TECH",
            "match_type": "keyword",
            "keyword": "开源技术峰会",
            "enabled": True,
            "auto_bookmark": True,
            "created_at": now - timedelta(days=2),
            "demo": DEMO_TAG,
        },
        {
            "_id": SUB_SCI_ID,
            "name": "晚间科学简报（无 EPG 时段录制）",
            "channel_id": "DEMO-SCI",
            "match_type": "schedule",
            "schedule_time": "20:00",
            "duration_minutes": 30,
            "weekdays": [0, 1, 2, 3, 4],
            "enabled": True,
            "created_at": now - timedelta(days=1),
            "demo": DEMO_TAG,
        },
    ]

    epg_programs = [
        {
            "_id": ObjectId("69d000000000000000000801"),
            "channel_id": "DEMO-TECH",
            "title": "开源技术峰会 2026：低功耗 NAS 本地 AI 录播实践",
            "start_time": now - timedelta(hours=2),
            "end_time": now - timedelta(hours=1, minutes=30),
            "description": "使用纯合成测试流展示自托管录播与可追溯摘要。",
            "demo": DEMO_TAG,
        },
        {
            "_id": ObjectId("69d000000000000000000802"),
            "channel_id": "DEMO-TECH",
            "title": "容器化边缘媒体管线工作坊",
            "start_time": now + timedelta(hours=2),
            "end_time": now + timedelta(hours=3),
            "description": "演示 EPG 自动预约与多源健康度管理。",
            "demo": DEMO_TAG,
        },
        {
            "_id": ObjectId("69d000000000000000000803"),
            "channel_id": "DEMO-CAMPUS",
            "title": "校园公开课：自托管容器网络与媒体流水线设计",
            "start_time": now + timedelta(hours=1),
            "end_time": now + timedelta(hours=2),
            "description": "无版权合成课程测试流。",
            "demo": DEMO_TAG,
        },
    ]

    push_events = [
        {
            "_id": ObjectId("69d000000000000000000901"),
            "summary_id": SUM_TECH_ID,
            "recording_id": REC_TECH_ID,
            "provider": "email (demo)",
            "status": "delivered",
            "updated_at": now - timedelta(hours=1, minutes=39),
            "demo": DEMO_TAG,
        },
        {
            "_id": ObjectId("69d000000000000000000902"),
            "summary_id": SUM_SCI_ID,
            "recording_id": REC_SCI_ID,
            "provider": "email (demo)",
            "status": "delivered",
            "updated_at": now - timedelta(hours=3, minutes=39),
            "demo": DEMO_TAG,
        },
    ]

    bookmarks = [
        {
            "_id": ObjectId("69d000000000000000000a01"),
            "user": "default",
            "item_type": "summary",
            "item_id": SUM_TECH_ID,
            "note": "Demo 示例收藏：点击可追溯引文秒跳对应秒数",
            "created_at": now - timedelta(hours=1, minutes=38),
            "demo": DEMO_TAG,
        },
    ]

    settings = [
        {
            "key": "recording_encode",
            "value": {
                "enabled": True,
                "backend": "auto",
                "schedule_enabled": True,
                "schedule_start": "01:00",
                "schedule_end": "06:30",
                "cpu_threads": 2,
                "nice": 15,
                "skip_if_larger": True,
                "keep_original": False,
                "height": 720,
                "crf": 26,
                "preset": "veryfast",
            },
            "demo": DEMO_TAG,
            "updated_at": now,
        },
        {
            "key": "watch_storage",
            "value": {
                "max_concurrent_channels": 3,
                "retention_days": 7,
                "cache_limit_gb": 4.0,
                "evidence_limit_gb": 2.0,
            },
            "demo": DEMO_TAG,
            "updated_at": now,
        },
    ]

    return {
        "channels": channels,
        "sources": sources,
        "recordings": recordings,
        "transcripts": transcripts,
        "summaries": [tech_summary, sci_summary],
        "watch_terms": watch_terms,
        "watch_rules": watch_rules,
        "watch_runtime": watch_runtime,
        "watch_coverage": watch_coverage,
        "watch_events": watch_events,
        "subscriptions": subscriptions,
        "epg_programs": epg_programs,
        "push_events": push_events,
        "bookmarks": bookmarks,
        "settings": settings,
    }


def seed_demo_database(
    database,
    *,
    stream_base_url: str = "http://demo-streams:8099",
    recordings_root: Path | None = None,
    watch_media_root: Path | None = None,
    reset: bool = False,
    skip_media: bool = False,
    now: datetime | None = None,
    locale: str = "zh-CN",
) -> dict[str, int]:
    """Idempotently populate MongoDB with synthetic demo documents."""
    rec_root = recordings_root or Path(os.environ.get("RECORDINGS_ROOT", "/data/recordings"))
    wm_root = watch_media_root or Path(os.environ.get("WATCH_MEDIA_ROOT", "/data/watch-media"))
    media_paths = _generate_synthetic_media(rec_root, wm_root, skip_media=skip_media)
    dataset = build_demo_dataset(
        now=now,
        stream_base_url=stream_base_url,
        media_paths=media_paths,
        locale=locale,
    )

    if reset:
        for col_name in dataset:
            database[col_name].delete_many({"demo": DEMO_TAG})

    identity_fields = {"channels": "channel_id", "sources": "source_id", "settings": "key"}
    # Additional unique indexes in scripts/db/init_mongo.js. A user can recreate
    # a sample with the same business key and a new identifier.
    unique_fields = {
        "bookmarks": ("user", "item_type", "item_id"),
        "sources": ("channel_id", "url_key"),
        "epg_programs": ("channel_id", "start_time"),
        "transcripts": ("recording_id",),
        "summaries": ("recording_id",),
        "push_events": ("summary_id", "provider"),
    }
    counts: dict[str, int] = {}
    for col_name, docs in dataset.items():
        col = database[col_name]
        key = identity_fields.get(col_name, "_id")
        for doc in docs:
            # Retry missing rows without replacing edits or claiming untagged records.
            query = {key: doc[key]}
            if col_name in unique_fields:
                business_key = {field: doc[field] for field in unique_fields[col_name]}
                query = {"$or": [query, business_key]}
            col.update_one(query, {"$setOnInsert": doc}, upsert=True)
        counts[col_name] = len(docs)
    return counts


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(description="Seed synthetic royalty-free demo data into MongoDB.")
    parser.add_argument("--stream-base-url", default=os.environ.get("DEMO_STREAM_BASE_URL", "http://demo-streams:8099"))
    parser.add_argument("--locale", default=os.environ.get("DEMO_LOCALE", "zh-CN"), help="Seed locale (zh-CN or en).")
    parser.add_argument("--reset", action="store_true", help="Remove previously seeded demo documents before reseeding.")
    parser.add_argument("--skip-media", action="store_true", help="Skip synthetic MP4/JPEG file generation.")
    args = parser.parse_args()

    db = connect_database()
    counts = seed_demo_database(
        db,
        stream_base_url=args.stream_base_url,
        reset=args.reset,
        skip_media=args.skip_media,
        locale=args.locale,
    )
    logger.info("demo seed complete (locale=%s): %s", _normalize_demo_locale(args.locale), counts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
