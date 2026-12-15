"""Schedule and term inputs shared by the watch API and worker."""

import re
import unicodedata
from datetime import datetime, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, StringConstraints, field_validator

from iptv_pilot.scheduler.rules import occurrences

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
LocalTime = Annotated[str, StringConstraints(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")]
HAN_GAP = re.compile(r"(?<=[\u3400-\u9fff]) (?=[\u3400-\u9fff])")


def normalize(text):
    value = " ".join(unicodedata.normalize("NFKC", text).casefold().split())
    return HAN_GAP.sub("", value)


def valid_timezone(value):
    try:
        ZoneInfo(value)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise ValueError("时区无效") from exc
    return value


class Schedule(BaseModel):
    weekdays: list[Annotated[int, Field(ge=0, le=6)]] = Field(min_length=1, max_length=7)
    time: LocalTime
    duration_sec: int = Field(ge=60, le=86400)
    timezone: Text = "Asia/Shanghai"

    _valid_timezone = field_validator("timezone")(valid_timezone)


class QuietHours(BaseModel):
    start: LocalTime
    end: LocalTime


class Rule(BaseModel):
    name: Text
    channel_id: Text
    time_rule: Schedule
    keywords: list[Text] = Field(default_factory=list, max_length=50)
    term_ids: list[Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{24}$")]] = Field(
        default_factory=list, max_length=50
    )
    exclude: list[Text] = Field(default_factory=list, max_length=50)
    language: Literal["auto", "zh", "en", "ja", "ko"] = "auto"
    enabled: bool = False
    notify: bool = False
    quiet: QuietHours | None = None
    daily_limit: int = Field(default=3, ge=1, le=100)
    cooldown_minutes: int = Field(default=15, ge=1, le=1440)
    pre_seconds: int = Field(default=30, ge=0, le=300)
    post_seconds: int = Field(default=60, ge=0, le=300)
    screenshots: int = Field(default=2, ge=0, le=5)
    # Watch 2.0 intelligence policy.  Documents stored before rc.38 lack these
    # keys; readers must treat missing as these defaults.
    llm_triage: bool = True
    filter_noise: bool = True
    auto_catchup: Literal["off", "relevant_only", "always"] = "off"


class Term(BaseModel):
    name: Text
    aliases: list[Text] = Field(default_factory=list, max_length=25)
    channel_id: Text | None = None


def active_at(rule, instant):
    return any(window["start_time"] <= instant < window["end_time"]
               for window in occurrences(rule, instant, instant))


def _merge_intervals(intervals: list[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    if not intervals:
        return []
    ordered = sorted(intervals, key=lambda item: (item[0], item[1]))
    merged = [ordered[0]]
    for start, end in ordered[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end:
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


def conflict(rule: dict, others, now: datetime, max_concurrent: int = 1):
    """Check real UTC windows over the next calendar cycle including DST transitions.

    Same-channel overlapping rules must share the same transcription language.
    Across distinct channels, at most ``max_concurrent`` channels may be active
    at the same instant.
    """
    if not rule["enabled"]:
        return None
    limit = max(1, int(max_concurrent))
    horizon = now + timedelta(days=370)
    enabled_others = [other for other in others if other.get("enabled")]
    windows = list(occurrences(rule, now, horizon))
    if not windows:
        return None

    # 1) Same-channel overlapping rules must use the same language.
    for other in enabled_others:
        if other["channel_id"] != rule["channel_id"] or other["language"] == rule["language"]:
            continue
        index = 0
        for second in occurrences(other, now, horizon):
            while index < len(windows) and windows[index]["end_time"] <= second["start_time"]:
                index += 1
            if index == len(windows):
                break
            if windows[index]["start_time"] < second["end_time"]:
                return other

    # 2) Sweep-line across distinct channels to enforce concurrent channel cap.
    per_channel: dict[str, list[tuple[datetime, datetime]]] = {
        rule["channel_id"]: [(w["start_time"], w["end_time"]) for w in windows],
    }
    rep_rule: dict[str, dict] = {}
    for other in enabled_others:
        ch = other["channel_id"]
        other_windows = [(w["start_time"], w["end_time"]) for w in occurrences(other, now, horizon)]
        if not other_windows:
            continue
        per_channel.setdefault(ch, []).extend(other_windows)
        if ch != rule["channel_id"] and ch not in rep_rule:
            rep_rule[ch] = other

    if len(per_channel) <= limit:
        return None

    events: list[tuple[datetime, int, str]] = []
    for ch, spans in per_channel.items():
        for start, end in _merge_intervals(spans):
            if start < end:
                events.append((start, 1, ch))
                events.append((end, -1, ch))
    # Process interval ends (-1) before starts (+1) at the exact same instant.
    events.sort(key=lambda item: (item[0], item[1]))

    active: set[str] = set()
    target_ch = rule["channel_id"]
    for _, delta, ch in events:
        if delta < 0:
            active.discard(ch)
        else:
            active.add(ch)
            if len(active) > limit and target_ch in active:
                for other_ch in active:
                    if other_ch != target_ch and other_ch in rep_rule:
                        return rep_rule[other_ch]
    return None


def within_quiet_hours(rule, instant):
    quiet = rule.get("quiet")
    if not quiet:
        return False
    local = instant.astimezone(ZoneInfo(rule["time_rule"]["timezone"])).strftime("%H:%M")
    start, end = quiet["start"], quiet["end"]
    if start <= end:
        return start <= local < end
    return local >= start or local < end
