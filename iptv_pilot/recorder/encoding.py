"""Recording post-processing settings shared by the recorder, encoder and web UI.

Recordings are captured with ``-c copy`` for resilience, then optionally
transcoded to a smaller H.264 MP4 in the background.  The configuration lives
in ``settings.recording_encode`` so it can be changed from the management UI
without recreating containers; environment variables remain the default.
"""

from __future__ import annotations

import os
import re
from datetime import datetime
from typing import Any

ENCODE_KEY = "recording_encode"

DEFAULT_HEIGHT = 720
DEFAULT_CRF = 26
DEFAULT_BACKEND = "auto"
DEFAULT_VAAPI_DEVICE = "/dev/dri/renderD128"
DEFAULT_SCHEDULE_START = "01:00"
DEFAULT_SCHEDULE_END = "06:30"
DEFAULT_CPU_THREADS = 2
DEFAULT_NICE = 15

ALLOWED_HEIGHTS = {0, 480, 540, 720, 1080}
ALLOWED_PRESETS = {"ultrafast", "veryfast", "faster", "fast", "medium", "slow"}
ALLOWED_BACKENDS = {"auto", "vaapi", "cpu"}
CRF_RANGE = (18, 34)
CPU_THREADS_RANGE = (0, 16)
NICE_RANGE = (0, 19)

_HHMM_PATTERN = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*$")


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def _clamp(value: Any, fallback: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = fallback
    return min(maximum, max(minimum, parsed))


def normalize_hhmm(value: Any, fallback: str) -> str:
    if isinstance(value, str):
        match = _HHMM_PATTERN.match(value)
        if match:
            hour, minute = int(match.group(1)), int(match.group(2))
            if 0 <= hour <= 23 and 0 <= minute <= 59:
                return f"{hour:02d}:{minute:02d}"
    return fallback


def _minutes_of_day(hhmm: str) -> int:
    hour, minute = hhmm.split(":", 1)
    return int(hour) * 60 + int(minute)


def defaults() -> dict[str, Any]:
    backend = (os.getenv("RECORDING_ENCODE_BACKEND", DEFAULT_BACKEND) or DEFAULT_BACKEND).strip().lower()
    if backend not in ALLOWED_BACKENDS:
        backend = DEFAULT_BACKEND
    preset = (os.getenv("RECORDING_ENCODE_PRESET", "veryfast") or "veryfast").strip().lower()
    if preset not in ALLOWED_PRESETS:
        preset = "veryfast"
    return {
        "enabled": _env_bool("RECORDING_ENCODE_ENABLED", True),
        "height": _env_int("RECORDING_ENCODE_HEIGHT", DEFAULT_HEIGHT),
        "crf": _clamp(_env_int("RECORDING_ENCODE_CRF", DEFAULT_CRF), DEFAULT_CRF, *CRF_RANGE),
        "preset": preset,
        "keep_original": _env_bool("RECORDING_ENCODE_KEEP_ORIGINAL", False),
        "backend": backend,
        "vaapi_device": (os.getenv("RECORDING_ENCODE_VAAPI_DEVICE", DEFAULT_VAAPI_DEVICE) or DEFAULT_VAAPI_DEVICE).strip(),
        "schedule_enabled": _env_bool("RECORDING_ENCODE_SCHEDULE_ENABLED", False),
        "schedule_start": normalize_hhmm(os.getenv("RECORDING_ENCODE_SCHEDULE_START"), DEFAULT_SCHEDULE_START),
        "schedule_end": normalize_hhmm(os.getenv("RECORDING_ENCODE_SCHEDULE_END"), DEFAULT_SCHEDULE_END),
        "cpu_threads": _clamp(
            _env_int("RECORDING_ENCODE_CPU_THREADS", DEFAULT_CPU_THREADS),
            DEFAULT_CPU_THREADS,
            *CPU_THREADS_RANGE,
        ),
        "nice": _clamp(_env_int("RECORDING_ENCODE_NICE", DEFAULT_NICE), DEFAULT_NICE, *NICE_RANGE),
        "skip_if_larger": _env_bool("RECORDING_ENCODE_SKIP_IF_LARGER", True),
    }


def _normalize(value: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    height = int(value.get("height", base["height"]) or 0)
    if height not in ALLOWED_HEIGHTS:
        height = base["height"] if base["height"] in ALLOWED_HEIGHTS else DEFAULT_HEIGHT
    crf = _clamp(value.get("crf", base["crf"]), base["crf"], *CRF_RANGE)
    preset = str(value.get("preset", base["preset"]) or "veryfast").strip().lower()
    if preset not in ALLOWED_PRESETS:
        preset = base["preset"]
    backend = str(value.get("backend", base["backend"]) or base["backend"]).strip().lower()
    if backend not in ALLOWED_BACKENDS:
        backend = base["backend"]
    vaapi_device = str(value.get("vaapi_device", base["vaapi_device"]) or base["vaapi_device"]).strip()
    return {
        "enabled": bool(value.get("enabled", base["enabled"])),
        "height": height,
        "crf": crf,
        "preset": preset,
        "keep_original": bool(value.get("keep_original", base["keep_original"])),
        "backend": backend,
        "vaapi_device": vaapi_device or DEFAULT_VAAPI_DEVICE,
        "schedule_enabled": bool(value.get("schedule_enabled", base["schedule_enabled"])),
        "schedule_start": normalize_hhmm(value.get("schedule_start", base["schedule_start"]), base["schedule_start"]),
        "schedule_end": normalize_hhmm(value.get("schedule_end", base["schedule_end"]), base["schedule_end"]),
        "cpu_threads": _clamp(value.get("cpu_threads", base["cpu_threads"]), base["cpu_threads"], *CPU_THREADS_RANGE),
        "nice": _clamp(value.get("nice", base["nice"]), base["nice"], *NICE_RANGE),
        "skip_if_larger": bool(value.get("skip_if_larger", base["skip_if_larger"])),
    }


def load_settings(database) -> dict[str, Any]:
    base = defaults()
    if database is None:
        return base
    row = database.settings.find_one({"key": ENCODE_KEY})
    stored = (row or {}).get("value") or {}
    return _normalize(stored, base) if stored else base


def save_settings(database, value: dict[str, Any]) -> dict[str, Any]:
    from datetime import UTC, datetime

    base = load_settings(database)
    settings = _normalize(value, base)
    database.settings.update_one(
        {"key": ENCODE_KEY},
        {"$set": {"value": settings, "updated_at": datetime.now(UTC)}},
        upsert=True,
    )
    return settings


def in_encode_window(settings: dict[str, Any], now: datetime | None = None) -> bool:
    """Return True when background transcoding is allowed at ``now`` (local TZ)."""
    if not settings.get("schedule_enabled"):
        return True
    start = normalize_hhmm(settings.get("schedule_start"), DEFAULT_SCHEDULE_START)
    end = normalize_hhmm(settings.get("schedule_end"), DEFAULT_SCHEDULE_END)
    start_min = _minutes_of_day(start)
    end_min = _minutes_of_day(end)
    if start_min == end_min:
        return True
    if now is None:
        local = datetime.now().astimezone()
    elif now.tzinfo is not None:
        local = now.astimezone()
    else:
        local = now
    current_min = local.hour * 60 + local.minute
    if start_min < end_min:
        return start_min <= current_min < end_min
    return current_min >= start_min or current_min < end_min


def encode_window_label(settings: dict[str, Any]) -> str:
    start = normalize_hhmm(settings.get("schedule_start"), DEFAULT_SCHEDULE_START)
    end = normalize_hhmm(settings.get("schedule_end"), DEFAULT_SCHEDULE_END)
    return f"{start}–{end}"


def output_suffix() -> str:
    return ".mp4"
