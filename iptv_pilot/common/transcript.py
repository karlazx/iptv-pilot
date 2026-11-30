"""Search and subtitle rendering on the canonical, corrected transcript."""

import html
import math
import re
from typing import Literal

from iptv_pilot.common.chinese import simplified

TranscriptScript = Literal["simplified", "original"]
SCRIPT_SETTING = "transcript_display_script"


def display_script(database) -> TranscriptScript:
    row = database.settings.find_one({"_id": SCRIPT_SETTING}, {"value": 1}) or {}
    return "original" if row.get("value") == "original" else "simplified"


def script_for_recording(script: TranscriptScript, document) -> TranscriptScript:
    language = ((document or {}).get("asr_runtime") or {}).get("language")
    if language and language not in {"auto", "zh"}:
        return "original"
    return script


def display_text(text: str, script: TranscriptScript) -> str:
    return simplified(text) if script == "simplified" else text


def display_segments(segments, script, *, editable=False):
    if script == "original":
        return segments
    result = []
    for row in segments:
        original = row["text"]
        text = simplified(original)
        if text != original:
            row = {**row, "text": text}
            if editable:
                row["edit_text"] = original
        result.append(row)
    return result


def display_transcript(transcript, script):
    if transcript is None or script == "original":
        return transcript
    result = dict(transcript)
    if isinstance(result.get("full_text"), str):
        result["full_text"] = simplified(result["full_text"])
    if "segments" in result:
        result["segments"] = display_segments(result["segments"], script)
    return result


def search_segments(segments, query, script: TranscriptScript = "original"):
    needle = display_text((query or "").strip(), script).casefold()
    return [s for s in segments if not needle or needle in display_text(s["text"], script).casefold()]


def subtitles(segments, kind="srt", part_id=None):
    if kind not in {"srt", "vtt"}:
        raise ValueError("unsupported subtitle format")
    if part_id:
        segments = [s for s in segments if s.get("part_id", "main") == part_id]
    elif any(s.get("part_id", "main") != "main" for s in segments):
        raise ValueError("select a recording part for synchronized subtitles")

    def stamp(value):
        n = max(0, round(value * 1000))
        h, n = divmod(n, 3600000)
        m, n = divmod(n, 60000)
        s, ms = divmod(n, 1000)
        return f"{h:02}:{m:02}:{s:02}{',' if kind == 'srt' else '.'}{ms:03}"

    cues = []
    for segment in segments:
        start = float(segment.get("media_start", segment["start"]))
        end = float(segment.get("media_end", segment["end"]))
        if not math.isfinite(start) or not math.isfinite(end) or end <= max(0, start):
            continue
        # Strip cue separators and control characters from editable text.
        text = re.sub(r"[\x00-\x08\x0b-\x1f]", "", segment["text"])
        text = " ".join(text.split())
        if kind == "vtt":
            text = html.escape(text)
        text = text.replace("-->", "→")
        if text:
            cues.append(f"{len(cues)+1}\n{stamp(start)} --> {stamp(end)}\n{text}\n")
    return ("WEBVTT\n\n" if kind == "vtt" else "") + "\n".join(cues)
