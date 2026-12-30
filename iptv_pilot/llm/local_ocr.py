"""Manual local subtitle preview and opt-in screen text tracks."""

import argparse
import hashlib
import json
import math
import subprocess

from iptv_pilot.ocr import child
from iptv_pilot.ocr.config import OCRConfig
from iptv_pilot.ocr.extract import local_media

from .traceable import _sanitize_screen_text

SOURCE = "local-rapidocr-v1"


def _parts(recording):
    rows = recording.get("recording_parts") or [
        dict(offset=0, duration=recording.get("duration_sec"), path=recording.get("file_path"))
    ]
    previous = 0
    result = []
    for row in sorted(rows, key=lambda r: float(r["offset"])):
        start, duration = float(row["offset"]), float(row["duration"] or 0)
        if not math.isfinite(start + duration) or start < previous or duration <= 0:
            raise ValueError("invalid or overlapping parts")
        if not row.get("sealed", True):
            raise ValueError("unfinished part")
        path = local_media(row["path"] or "")
        stat = path.stat()
        result.append((start, duration, str(path.resolve()), stat.st_size, stat.st_mtime_ns))
        previous = start + duration
    return result


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def preview(recording):
    """Read one recording and return a deterministic, unselected candidate."""
    parts = _parts(recording)
    if len(parts) > 180:
        raise ValueError("too many parts")
    inputs = [
        dict(id=str(i), offset=start, path=path) for i, (start, _, path, *_) in enumerate(parts)
    ]
    result = child.process_parts_in_process(
        inputs, roi=(0, 0.18, 0.65, 1), config=OCRConfig(), known_watermarks=set()
    )
    if result["state"] != "done" or parts != _parts(recording):
        raise ValueError("incomplete decode or media changed")
    spans = []
    for row in result["spans"]:
        offset, duration, *_ = parts[int(row["part_id"])]
        start = max(offset, row["start"])
        end = min(offset + duration, max(start + 1, row["end"]))
        text = _sanitize_screen_text(row["text"])
        if text and end > start:
            spans.append(dict(start=start, end=end, text=text))
    return dict(
        source=SOURCE,
        schema_version=1,
        spans=spans,
        summary_hints_enabled=False,
        has_screen_text=bool(spans),
        version=_digest([SOURCE, repr(recording.get("_id")), parts, spans]),
    )


def select_track(database, recording_id, version, *, allow_summary=False):
    """Recheck the reviewed version and insert only. Never replace an existing track."""
    from pymongo.errors import DuplicateKeyError

    recording = database.recordings.find_one({"_id": recording_id})
    if not recording:
        raise ValueError("missing recording")
    reviewed_parts = _parts(recording)
    candidate = preview(recording)
    if not candidate["has_screen_text"] or candidate["version"] != version:
        raise ValueError("empty or changed preview")
    latest = database.recordings.find_one({"_id": recording_id})
    if not latest or _parts(latest) != reviewed_parts or _parts(recording) != reviewed_parts:
        raise ValueError("recording changed")
    candidate.update(_id=recording_id, state="done", summary_hints_enabled=allow_summary is True)
    tracks = database.screen_text_tracks
    try:
        tracks.insert_one(candidate)
    except DuplicateKeyError:
        if tracks.find_one({"_id": recording_id}) == candidate:
            return "unchanged"
        raise ValueError("existing track protected") from None
    return "selected"


def set_summary_permission(database, recording_id, reviewed_track, *, enabled):
    """Only change consent on the exact local track the caller reviewed."""
    if (
        reviewed_track.get("_id") != recording_id
        or reviewed_track.get("source") != SOURCE
        or reviewed_track.get("schema_version") != 1
        or type(enabled) is not bool
    ):
        raise ValueError("invalid local track or permission")
    result = database.screen_text_tracks.update_one(
        {"_id": recording_id, "$expr": {"$eq": ["$$ROOT", {"$literal": reviewed_track}]}},
        {"$set": {"summary_hints_enabled": enabled}},
    )
    if not result.matched_count:
        raise ValueError("track changed; review again")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("media")
    parser.add_argument("seconds", type=float)
    args = parser.parse_args()
    try:
        print(
            json.dumps(
                preview(dict(file_path=args.media, duration_sec=args.seconds)),
                ensure_ascii=False,
                indent=2,
            )
        )
    except (ValueError, RuntimeError, OSError, ImportError, subprocess.SubprocessError) as error:
        parser.error(str(error))
