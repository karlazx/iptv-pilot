"""Closed request and data contracts for the CLI manifest."""

from typing import Annotated, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Call(StrictBody):
    id: str = Field(pattern=r"^[a-z]+\.[a-z]+$", max_length=64)
    input: dict


class Pagination(StrictBody):
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=100000)


class Search(Pagination):
    q: str = Field(min_length=1, max_length=100)


class Recordings(Pagination):
    status: Annotated[str, Field(pattern=r"^[a-z_]{1,40}$")] | None = None


class Identity(StrictBody):
    id: str = Field(pattern=r"^[a-fA-F0-9]{24}$")


class Transcript(Identity, Pagination):
    pass


Item = TypeVar("Item")


class Page(StrictBody, Generic[Item]):
    items: list[Item]
    next_offset: int | None


class Channel(StrictBody):
    channel_id: str | None
    name: str | None


class Program(StrictBody):
    id: str | None
    title: str | None
    channel_id: str | None
    start_time: str | None
    end_time: str | None


class Recording(Program):
    program_title: str | None
    status: str | None
    summary_id: str | None
    media_state: str | None
    partial: bool | None


class Position(StrictBody):
    part_id: str | None
    start: float | None = None
    end: float | None = None
    media_start: float | None = None
    media_end: float | None = None
    point_index: float | None = None


class Segment(Position):
    id: str | None
    text: str | None
    recording_id: str


class Evidence(Position):
    segment_id: str | None
    quote: str | None


class Summary(StrictBody):
    id: str
    recording_id: str | None
    program_title: str | None
    created_at: str | None
    summary_text: str | None
    key_points: list[str]
    evidence: list[Evidence]


class Parameters(StrictBody):
    name: str
    match_type: str
    keyword: str
    channel_id: None
    time_rule: None
    asr_enabled: bool
    live_asr_enabled: bool
    asr_model: str
    llm_enabled: bool
    push_enabled: bool
    auto_bookmark: bool
    post_roll_seconds: int
    capture_policy: str
    enabled: bool


class Effects(StrictBody):
    continuous: bool
    all_channels: bool
    record_future_matches: bool
    asr_enabled: bool
    live_asr_enabled: bool
    may_incur_model_cost: bool
    push_enabled: bool


class Plan(StrictBody):
    plan_id: str
    expires_at: str
    parameters: Parameters
    effects: Effects
    preview_from: str
    preview_until: str
    matches: list[Program]
    truncated: bool


class Receipt(StrictBody):
    subscription_id: str
