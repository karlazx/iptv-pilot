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


class Term(BaseModel):
    name: Text
    aliases: list[Text] = Field(default_factory=list, max_length=25)
    channel_id: Text | None = None


def active_at(rule, instant):
    return any(window["start_time"] <= instant < window["end_time"]
               for window in occurrences(rule, instant, instant))


def conflict(rule: dict, others, now: datetime):
    """Check real UTC windows over the next calendar cycle including DST transitions."""
    if not rule["enabled"]:
        return None
    horizon = now + timedelta(days=370)
    windows = list(occurrences(rule, now, horizon))
    for other in others:
        same_channel = rule["channel_id"] == other["channel_id"]
        if not other["enabled"] or (same_channel and rule["language"] == other["language"]):
            continue
        index = 0
        for second in occurrences(other, now, horizon):
            while index < len(windows) and windows[index]["end_time"] <= second["start_time"]:
                index += 1
            if index == len(windows):
                break
            if windows[index]["start_time"] < second["end_time"]:
                return other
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
