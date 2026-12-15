from __future__ import annotations

import logging
import os
import re
import secrets
import time as time_module
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urljoin, urlparse
from zoneinfo import ZoneInfo

import httpx
import uvicorn
from bson import ObjectId
from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator
from pymongo import ReturnDocument

from iptv_pilot import __version__
from iptv_pilot.common.db import configure_logging, connect_database
from iptv_pilot.common.live_paths import channel_cache_directory
from iptv_pilot.common.media_refs import MediaBusy, MediaReader
from iptv_pilot.common.transcript import (
    SCRIPT_SETTING,
    TranscriptScript,
    display_script,
    display_segments,
    display_text,
    display_transcript,
    script_for_recording,
    search_segments,
    subtitles,
)
from iptv_pilot.extensions import load_host
from iptv_pilot.push import settings as push_settings
from iptv_pilot.push.providers import EmailProvider
from iptv_pilot.recorder import encoding as recording_encoding
from iptv_pilot.settings import SECTIONS, load_catchup, load_live_normalize, load_media, public_all
from iptv_pilot.sources import resolver, store
from iptv_pilot.sources.catchup import (
    channel_catchup_hosts,
    is_allowed_catchup_url,
    normalize_timezone,
    public_catchup,
    redact_stream_url,
    redact_urls_in_text,
    refresh_catchup_auth,
    render_catchup_url,
    url_host_key,
)
from iptv_pilot.sources.importing import apply_import, preview_import
from iptv_pilot.sources.models import (
    ordered_sources,
    source_group,
    source_group_query,
    source_public,
    url_key,
)
from iptv_pilot.watch import enabled as watch_enabled
from iptv_pilot.watch.api import router as watch_router
from iptv_pilot.web.hls_vod import hls_vod_manager, is_ts_media
from iptv_pilot.web.live import (
    CATCHUP_TOKEN_MIN_LIFETIME_SECONDS,
    LiveProxyError,
    LiveTokenSigner,
    is_vod_playlist,
    live_media_type,
    open_live_response,
    read_live_response,
    response_is_playlist,
    rewrite_hls_manifest,
)
from iptv_pilot.web.media import (
    MediaNotFoundError,
    MediaPathError,
    MediaPreparationError,
    download_media_type,
    prepare_browser_media,
    resolve_recording_file,
)

database = None
live_http_client: httpx.AsyncClient | None = None
live_signer = LiveTokenSigner(lifetime_seconds=int(load_media(None)["live_token_ttl_seconds"]))
normalized_live_root = Path(os.getenv("LIVE_NORMALIZE_ROOT", "/data/media-cache/live-hls"))


def media_settings() -> dict:
    return load_media(database)


def live_normalize_settings() -> dict:
    return load_live_normalize(database)


def normalized_channel_ids() -> set[str]:
    return {
        value.strip()
        for value in live_normalize_settings()["channels"].split(",")
        if value.strip()
    }


def refresh_live_signer() -> LiveTokenSigner:
    live_signer.lifetime_seconds = int(media_settings()["live_token_ttl_seconds"])
    return live_signer

# Live buffer profiles. ``buffer_duration`` maps to hls.js ``maxBufferLength``
# and ``live_sync`` to ``liveSyncDurationCount``. The balanced profile matches
# the historical hard-coded defaults (60s / 10 segments).
LIVE_BUFFER_PROFILES = {
    "low": {"label": "低延迟", "buffer_duration": 15, "live_sync": 4},
    "balanced": {"label": "平衡", "buffer_duration": 60, "live_sync": 10},
    "smooth": {"label": "流畅", "buffer_duration": 120, "live_sync": 15},
}
LIVE_BUFFER_DEFAULT = "balanced"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global database, live_http_client
    configure_logging()
    database = connect_database()
    from iptv_pilot.llm.traceable import setup as setup_analysis

    setup_analysis(database)
    from iptv_pilot.web.pagination import setup as setup_pagination

    setup_pagination(database)
    live_http_client = httpx.AsyncClient(
        follow_redirects=True,
        timeout=httpx.Timeout(float(load_media(database)["live_proxy_timeout_seconds"])),
        limits=httpx.Limits(max_connections=40, max_keepalive_connections=20, keepalive_expiry=60),
    )
    try:
        yield
    finally:
        await live_http_client.aclose()
        live_http_client = None


app = FastAPI(title="IPTVPilot API", version=__version__, lifespan=lifespan)
static_directory = Path(__file__).with_name("static")
app.mount("/static", StaticFiles(directory=static_directory), name="static")

_extensions = load_host()
for _router in _extensions.routers:
    app.include_router(_router)
for _page in _extensions.pages:
    app.mount(f"/extensions/{_page['id']}", StaticFiles(directory=_page["static_dir"]), name=f"extension-{_page['id']}")


@app.get("/api/extensions/pages")
def extension_pages() -> list[dict]:
    return load_host().public_pages()

_origins = [
    value.strip() for value in os.getenv("WEB_CORS_ORIGINS", "").split(",") if value.strip()
]
if _origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )


class TimeRule(BaseModel):
    weekday: int | None = Field(default=None, ge=0, le=6)
    weekdays: list[int] | None = None
    time: str | None = Field(default=None, pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    tolerance_min: int = Field(default=0, ge=0, le=180)
    timezone: str = "Asia/Shanghai"
    duration_sec: int | None = Field(default=None, ge=60, le=43200)

    @model_validator(mode="after")
    def validate_weekdays(self):
        if self.weekdays is not None and any(value < 0 or value > 6 for value in self.weekdays):
            raise ValueError("星期值必须在 0 到 6 之间")
        try:
            ZoneInfo(self.timezone)
        except Exception as exc:
            raise ValueError("时区无效") from exc
        return self


class SubscriptionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    match_type: Literal["keyword", "channel_time", "channel_schedule"]
    keyword: str | None = None
    channel_id: str | None = None
    time_rule: TimeRule | None = None
    asr_enabled: bool = True
    live_asr_enabled: bool = True
    asr_model: Literal["tiny", "base", "small", "medium"] = "small"
    llm_enabled: bool = True
    push_enabled: bool = True
    auto_bookmark: bool = False
    post_roll_seconds: int = Field(default=180, ge=60, le=600)
    capture_policy: Literal["prefer_catchup", "live_only"] = "prefer_catchup"
    enabled: bool = True

    @model_validator(mode="after")
    def validate_match(self):
        if self.match_type == "keyword" and not (self.keyword or "").strip():
            raise ValueError("关键词不能为空")
        if self.match_type in {"channel_time", "channel_schedule"} and (not self.channel_id or not self.time_rule):
            raise ValueError("频道和时间规则不能为空")
        if self.match_type == "channel_schedule" and (not self.time_rule.time or not self.time_rule.duration_sec):
            raise ValueError("独立时段录制必须填写开始时刻和持续时长")
        if self.match_type == "channel_schedule" and self.time_rule.weekdays == []:
            raise ValueError("请至少选择一个星期")
        return self


class SubscriptionUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    match_type: Literal["keyword", "channel_time", "channel_schedule"] | None = None
    keyword: str | None = None
    channel_id: str | None = None
    time_rule: TimeRule | None = None
    asr_enabled: bool | None = None
    live_asr_enabled: bool | None = None
    asr_model: Literal["tiny", "base", "small", "medium"] | None = None
    llm_enabled: bool | None = None
    push_enabled: bool | None = None
    auto_bookmark: bool | None = None
    post_roll_seconds: int | None = Field(default=None, ge=60, le=600)
    capture_policy: Literal["prefer_catchup", "live_only"] | None = None
    enabled: bool | None = None


class ManualRecordingCreate(BaseModel):
    channel_id: str
    duration_sec: int = Field(default=30, ge=10, le=600)
    program_title: str = Field(default="手工录制", min_length=1, max_length=100)
    asr_enabled: bool = True
    live_asr_enabled: bool = True
    asr_model: Literal["tiny", "base", "small", "medium"] = "base"
    llm_enabled: bool = True
    push_enabled: bool = True


class BookmarkCreate(BaseModel):
    user: str = "default"
    item_type: Literal["recording", "summary"]
    item_id: str
    note: str = ""


class StreamSelection(BaseModel):
    index: int | None = None


class ChannelAdminUpdate(BaseModel):
    name_override: str | None = Field(default=None, max_length=100)
    category_override: str | None = Field(default=None, max_length=40)
    sort_weight: int | None = Field(default=None, ge=-100000, le=100000)
    disabled: bool | None = None

    @model_validator(mode="after")
    def at_least_one(self):
        fields = self.model_fields_set
        if not any(key in fields for key in ("name_override", "category_override", "sort_weight", "disabled")):
            raise ValueError("没有提供可更新的频道字段")
        return self


class ChannelBatchUpdate(BaseModel):
    channel_ids: list[str] = Field(min_length=1, max_length=200)
    disabled: bool


class ChannelSourceInput(BaseModel):
    url: str = Field(min_length=1, max_length=2000)
    name: str = Field(default="", max_length=100)

    @model_validator(mode="after")
    def validate_url(self):
        parsed = urlparse(self.url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("直播地址必须是有效的 HTTP(S) URL")
        return self


class ChannelSourcesUpdate(BaseModel):
    """Replace the user-managed source list of an existing channel."""

    sources: list[ChannelSourceInput] = Field(min_length=1, max_length=20)
    primary_index: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def validate_index(self):
        if self.primary_index >= len(self.sources):
            raise ValueError("首选源索引超出范围")
        keys = [url_key(row.url) for row in self.sources]
        if len(keys) != len(set(keys)):
            raise ValueError("同一频道不能重复添加相同的直播源地址")
        return self


class ChannelCreate(BaseModel):
    channel_id: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=100)
    # ``m3u_url`` is the single-source legacy field; new clients send ``sources``.
    m3u_url: str | None = Field(default=None, max_length=2000)
    sources: list[ChannelSourceInput] = Field(default_factory=list, max_length=20)
    category: str = Field(default="地方与其他", max_length=40)
    enabled: bool = True

    @model_validator(mode="after")
    def validate_sources(self):
        if not self.sources and self.m3u_url:
            self.sources = [ChannelSourceInput(url=self.m3u_url)]
        if not self.sources:
            raise ValueError("至少要填写一条直播源 URL")
        if self.m3u_url is None:
            self.m3u_url = self.sources[0].url
        else:
            parsed = urlparse(self.m3u_url)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                raise ValueError("直播地址必须是有效的 HTTP(S) URL")
        keys: set[str] = set()
        for row in self.sources:
            key = url_key(row.url)
            if key in keys:
                raise ValueError("同一频道不能重复添加相同的直播源地址")
            keys.add(key)
        return self


class SourceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    url: str = Field(min_length=1, max_length=2000)
    note: str = Field(default="", max_length=200)
    enabled: bool = True
    channel_id: str | None = Field(default=None, max_length=100)
    set_preferred: bool = False

    @model_validator(mode="after")
    def validate_url(self):
        parsed = urlparse(self.url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("地址必须是有效的 HTTP(S) URL")
        return self


class SourceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    url: str | None = Field(default=None, min_length=1, max_length=2000)
    note: str | None = Field(default=None, max_length=200)
    enabled: bool | None = None
    channel_id: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def validate_url(self):
        if self.url is not None:
            parsed = urlparse(self.url)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                raise ValueError("地址必须是有效的 HTTP(S) URL")
        return self


class SourceTestRequest(BaseModel):
    url: str | None = Field(default=None, max_length=2000)
    source_id: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def require_target(self):
        if not (self.url or "").strip() and not (self.source_id or "").strip():
            raise ValueError("必须提供待测线路 URL 或 source_id")
        return self


class SourceActivation(BaseModel):
    mode: Literal["temporary", "preferred"] = "temporary"


class SourceReorder(BaseModel):
    channel_id: str = Field(min_length=1, max_length=100)
    source_ids: list[str] = Field(min_length=1, max_length=200)


class ChannelSourceSelection(BaseModel):
    source_id: str = Field(min_length=1, max_length=100)
    mode: Literal["temporary", "preferred"] = "temporary"


class SourceImportRequest(BaseModel):
    source: str | None = Field(default=None, max_length=2000)
    content: str | None = Field(default=None, max_length=10_000_000)
    filename: str | None = Field(default=None, max_length=255)
    batch_name: str | None = Field(default=None, max_length=60)
    match: list[Literal["tvg_id", "name", "normalized_name"]] = Field(
        default_factory=lambda: ["tvg_id", "name", "normalized_name"]
    )
    import_mode: Literal["backup_live", "preferred_live", "catchup_only"] = "backup_live"
    create_missing_channels: bool = False
    dry_run: bool = True

    @model_validator(mode="after")
    def require_source_or_content(self):
        if not (self.source or "").strip() and not (self.content or "").strip():
            raise ValueError("请上传本地 M3U/TXT 文件、粘贴列表内容，或填写 HTTP(S) 订阅地址")
        return self


class SourceBatchAction(BaseModel):
    batch_key: str = Field(min_length=1, max_length=120)


class SourceBatchToggle(BaseModel):
    batch_key: str = Field(min_length=1, max_length=120)
    enabled: bool


class CatchupClearRequest(BaseModel):
    batch_name: str | None = Field(default=None, max_length=120)
    channel_ids: list[str] | None = Field(default=None, max_length=500)


class ChannelCatchupUpdate(BaseModel):
    enabled: bool = True
    mode: Literal["default", "append", "shift", "flussonic"] = "default"
    source_template: str = Field(default="", max_length=2000)
    base_url: str = Field(default="", max_length=2000)
    days: int = Field(default=7, ge=1, le=30)
    timezone: str = Field(default="Asia/Shanghai", max_length=64)

    @model_validator(mode="after")
    def validate_timezone(self):
        try:
            ZoneInfo(self.timezone)
        except Exception as exc:
            raise ValueError("回放时区无效") from exc
        return self


class CatchupRefreshAuthRequest(BaseModel):
    sample_url: str | None = Field(default=None, max_length=4000)
    param_name: str | None = Field(default=None, max_length=100)
    param_value: str | None = Field(default=None, max_length=2000)
    channel_ids: list[str] | None = Field(default=None, max_length=500)


class CatchupRecordingCreate(BaseModel):
    channel_id: str = Field(min_length=1, max_length=100)
    start_time: datetime
    end_time: datetime
    program_title: str = Field(default="", max_length=200)
    asr_enabled: bool = True
    asr_model: Literal["tiny", "base", "small", "medium"] = "small"
    llm_enabled: bool = True
    push_enabled: bool = False


class BufferProfileUpdate(BaseModel):
    profile: Literal["low", "balanced", "smooth"]


class PushEmailConfig(BaseModel):
    host: str = Field(default="", max_length=200)
    port: int = Field(default=465, ge=1, le=65535)
    username: str = Field(default="", max_length=200)
    password: str = Field(default="", max_length=500)
    sender: str = Field(default="", max_length=200)
    recipient: str = Field(default="", max_length=500)
    use_ssl: bool = True


class PushConfigUpdate(BaseModel):
    provider: Literal["none", "email"] = "none"
    email: PushEmailConfig = Field(default_factory=PushEmailConfig)
    # None = keep stored value (partial saves must not clear it); "" = explicitly
    # disable the deep-link buttons; a URL = enable them.
    web_base_url: str | None = Field(default=None, max_length=500)


class RecordingEncodeUpdate(BaseModel):
    enabled: bool = True
    height: Literal[0, 480, 540, 720, 1080] = 720
    crf: int = Field(default=26, ge=18, le=34)
    preset: Literal["ultrafast", "veryfast", "faster", "fast", "medium", "slow"] = "veryfast"
    keep_original: bool = False
    backend: Literal["auto", "vaapi", "cpu"] = "auto"
    schedule_enabled: bool = False
    schedule_start: str = Field(default="01:00", pattern=r"^\d{1,2}:\d{2}$")
    schedule_end: str = Field(default="06:30", pattern=r"^\d{1,2}:\d{2}$")
    cpu_threads: int = Field(default=2, ge=0, le=16)
    nice: int = Field(default=15, ge=0, le=19)
    skip_if_larger: bool = True


def serialize(value: Any) -> Any:
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, list):
        return [serialize(item) for item in value]
    if isinstance(value, dict):
        return {key: serialize(item) for key, item in value.items()}
    return value


def object_id(value: str) -> ObjectId:
    try:
        return ObjectId(value)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="对象 ID 无效") from exc


logger = logging.getLogger(__name__)


@app.middleware("http")
async def api_authentication(request: Request, call_next):
    token = os.getenv("WEB_API_TOKEN", "")
    if token and request.url.path.startswith("/api/"):
        supplied = request.headers.get("authorization", "")
        if not secrets.compare_digest(supplied, f"Bearer {token}"):
            return JSONResponse(status_code=401, content={"detail": "API 访问令牌无效"})
    return await call_next(request)


def watch_recording_playback(recording, event, background):
    from iptv_pilot.watch.recordings import media_reference

    reference = media_reference(recording, event)
    identity = str(recording["_id"])
    if part_id := reference.get("part_id"):
        recording, _ = sealed_part(identity, part_id)
        identity = f"{identity}-{part_id}"
    return playable_response(identity, recording, background)


app.include_router(watch_router(lambda: database, serialize, object_id,
                                recording_playback=watch_recording_playback))


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    html = static_directory.joinpath("index.html").read_text(encoding="utf-8")
    return html.replace("<body>", '<body class="watch-enabled">', 1) if watch_enabled() else html


@app.get("/health")
def health() -> dict:
    database.command("ping")
    return {"status": "ok", "time": datetime.now(UTC).isoformat()}


_CHANNEL_CATEGORY_ORDER = ["央视频道", "卫视频道", "国际频道", "地方与其他"]


def _default_category(channel: dict) -> str:
    """Derive a channel's default category from its M3U group-title or name."""
    group = (channel.get("raw_m3u") or {}).get("group-title") or ""
    cleaned = re.sub(r"^[^\w一-鿿]+", "", group.strip())
    name = f"{channel.get('name', '')} {channel.get('channel_id', '')}".lower()
    if "央视" in cleaned or re.match(r"^(cctv|cgtn)", channel.get("channel_id", ""), re.I):
        return "央视频道"
    if "国际" in cleaned or re.search(r"nhk|bbc|cna|al jazeera|france 24|arirang|cgtn", name):
        return "国际频道"
    if "卫视" in cleaned or "卫视" in name:
        return "卫视频道"
    return "地方与其他"


def channel_display(channel: dict) -> dict:
    """Apply user overrides (name/category) and expose derived category for the frontend."""
    result = dict(channel)
    result["name"] = channel.get("name_override") or channel.get("name") or channel.get("channel_id")
    result["category"] = channel.get("category_override") or _default_category(channel)
    if "m3u_url" in result and result["m3u_url"]:
        result["m3u_url"] = redact_stream_url(result["m3u_url"])
    if "catchup" in result:
        result["catchup"] = public_catchup(result.get("catchup"))
    return result


@app.get("/api/channels")
def channels(category: str | None = None, include_disabled: bool = False) -> list[dict]:
    query: dict[str, Any] = {}
    if not include_disabled:
        query.update({"enabled": True, "disabled": {"$ne": True}, "m3u_url": {"$exists": True}})
    rows = [
        channel_display(row)
        for row in database.channels.find(
            query, {"raw_m3u": 0, "stream_candidates": 0, "stream_quality": 0}
        )
    ]
    if category:
        rows = [row for row in rows if row.get("category") == category]
    rows.sort(key=lambda row: (row.get("sort_weight") is None, -(row.get("sort_weight") or 0), row.get("name", "")))
    return serialize(rows)


def enabled_channel(channel_id: str) -> dict:
    channel = database.channels.find_one(
        {"channel_id": channel_id, "enabled": True, "disabled": {"$ne": True}, "m3u_url": {"$exists": True}}
    )
    if not channel:
        raise HTTPException(status_code=404, detail="该频道当前无法观看直播")
    return channel


@app.get("/api/channels/admin")
def channels_admin() -> list[dict]:
    """Full channel list for the management page, including disabled and stream-less rows."""
    rows = [
        channel_display(row)
        for row in database.channels.find({}, {"stream_quality": 0}).sort("name", 1)
    ]
    counts = {
        item["_id"]: item["count"]
        for item in database.sources.aggregate(
            [{"$match": {"channel_id": {"$ne": None}}}, {"$group": {"_id": "$channel_id", "count": {"$sum": 1}}}]
        )
    }
    for row in rows:
        row["stream_count"] = counts.get(row["channel_id"], len(row.get("stream_candidates") or []))
        row["source_locked"] = bool(row.get("preferred_source_id"))
        row["active_state"] = row.get("active_state") or "primary"
        row["epg_matched"] = row.get("epg_source") == "xmltv"
        row.pop("stream_candidates", None)
        row.pop("raw_m3u", None)
    return serialize(rows)


@app.patch("/api/channels/{channel_id}")
def update_channel_admin(channel_id: str, payload: ChannelAdminUpdate) -> dict:
    current = database.channels.find_one({"channel_id": channel_id})
    if not current:
        raise HTTPException(status_code=404, detail="频道不存在")
    update: dict[str, Any] = {}
    for key in ("name_override", "category_override", "sort_weight", "disabled"):
        if key in payload.model_fields_set:
            value = getattr(payload, key)
            if value is None:
                update["$unset"] = {**(update.get("$unset") or {}), key: ""}
            else:
                update.setdefault("$set", {})[key] = value
    update.setdefault("$set", {})["updated_at"] = datetime.now(UTC)
    database.channels.update_one({"channel_id": channel_id}, update)
    row = database.channels.find_one({"channel_id": channel_id})
    display = channel_display(row)
    display["stream_count"] = database.sources.count_documents({"channel_id": channel_id})
    return serialize(display)


@app.post("/api/channels/batch")
def batch_channel_admin(payload: ChannelBatchUpdate) -> dict:
    result = database.channels.update_many(
        {"channel_id": {"$in": payload.channel_ids}},
        {"$set": {"disabled": payload.disabled, "updated_at": datetime.now(UTC)}},
    )
    return {"matched": result.matched_count, "modified": result.modified_count}


@app.post("/api/channels", status_code=201)
def create_channel(payload: ChannelCreate) -> dict:
    existing = database.channels.find_one({"channel_id": payload.channel_id})
    if existing:
        raise HTTPException(
            status_code=409,
            detail="频道 ID 已存在，并会在下次直播源同步时被覆盖",
        )
    document = payload.model_dump()
    document.pop("sources", None)
    document["source"] = "manual"
    document["created_at"] = datetime.now(UTC)
    document["updated_at"] = document["created_at"]
    document["stream_candidates"] = [row.url for row in payload.sources]
    document["source_policy"] = "locked_primary"
    database.channels.insert_one(document)
    primary = payload.sources[0]
    source = store.create_source(
        database,
        channel_id=payload.channel_id,
        url=primary.url,
        label=primary.name or payload.name,
        kind="custom",
        provider="手动添加",
        origin="custom",
        locked=True,
        priority=0,
    )
    store.set_preferred(database, payload.channel_id, source["source_id"])
    for index, row in enumerate(payload.sources[1:], start=1):
        if store.duplicate_url(database, payload.channel_id, row.url):
            continue
        store.create_source(
            database,
            channel_id=payload.channel_id,
            url=row.url,
            label=row.name or f"{payload.name} 备用 {index}",
            kind="custom",
            provider="手动添加",
            origin="custom",
            priority=index,
        )
    row = database.channels.find_one({"channel_id": payload.channel_id})
    display = channel_display(row)
    display["stream_count"] = database.sources.count_documents({"channel_id": payload.channel_id})
    return serialize(display)


@app.put("/api/channels/{channel_id}/sources")
def replace_channel_sources(channel_id: str, payload: ChannelSourcesUpdate) -> dict:
    """Replace the user-managed source list of a channel from the channel editor."""
    try:
        result = store.replace_user_sources(
            database,
            channel_id,
            [row.model_dump() for row in payload.sources],
            primary_index=payload.primary_index,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return serialize({**result, **channel_stream_options(channel_id)})


@app.put("/api/channels/{channel_id}/catchup")
def update_channel_catchup(channel_id: str, payload: ChannelCatchupUpdate) -> dict:
    """Configure or toggle catchup / TVOD playback template for a single channel."""
    channel = database.channels.find_one({"channel_id": channel_id})
    if not channel:
        raise HTTPException(status_code=404, detail="频道不存在")
    existing = channel.get("catchup") if isinstance(channel.get("catchup"), dict) else {}
    raw_template = payload.source_template.strip()
    if (not raw_template or "***" in raw_template) and existing.get("source_template"):
        raw_template = str(existing.get("source_template"))
    raw_base = payload.base_url.strip()
    if (not raw_base or "***" in raw_base) and existing.get("base_url"):
        raw_base = str(existing.get("base_url"))

    if payload.enabled:
        if payload.mode == "default":
            parsed = urlparse(raw_template)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                raise HTTPException(status_code=422, detail="default 模式必须填写有效的 HTTP(S) 回放模板 URL")
        elif payload.mode == "append" and not raw_template:
            raise HTTPException(status_code=422, detail="append 模式必须填写 catchup-source 参数模板")

    now = datetime.now(UTC)
    template_changed = raw_template != existing.get("source_template") or raw_base != existing.get("base_url")
    catchup_doc = {
        "enabled": payload.enabled,
        "mode": payload.mode,
        "source_template": raw_template,
        "base_url": raw_base,
        "days": payload.days,
        "timezone": normalize_timezone(payload.timezone),
        "health": "ok" if template_changed else (existing.get("health") or "ok"),
        "last_error": None if template_changed else existing.get("last_error"),
        "auth_alert_until": None if template_changed else existing.get("auth_alert_until"),
        "auth_updated_at": now if template_changed else existing.get("auth_updated_at"),
    }
    database.channels.update_one(
        {"channel_id": channel_id},
        {"$set": {"catchup": catchup_doc, "updated_at": now}},
    )
    return serialize({"channel_id": channel_id, "catchup": public_catchup(catchup_doc)})


@app.delete("/api/channels/{channel_id}", status_code=204, response_class=Response)
def delete_channel(channel_id: str) -> Response:
    current = database.channels.find_one({"channel_id": channel_id})
    if not current:
        raise HTTPException(status_code=404, detail="频道不存在")
    if current.get("source") == "iptv-api":
        raise HTTPException(
            status_code=409,
            detail="直播源同步的频道不可删除，只能禁用",
        )
    active_subscriptions = database.subscriptions.count_documents(
        {"channel_id": channel_id, "enabled": True}, limit=1
    )
    if active_subscriptions:
        raise HTTPException(
            status_code=409,
            detail="该频道存在未结束的订阅，无法删除；请先停用或删除相关订阅",
        )
    database.channels.delete_one({"channel_id": channel_id})
    database.sources.delete_many({"channel_id": channel_id})
    return Response(status_code=204)


@app.get("/api/channels/{channel_id}/detail")
def channel_detail(channel_id: str) -> dict:
    """Channel detail drawer: stream list, recent recordings, EPG match status."""
    channel = database.channels.find_one({"channel_id": channel_id})
    if not channel:
        raise HTTPException(status_code=404, detail="频道不存在")
    recordings = list(
        database.recordings.find(
            {"channel_id": channel_id}, {"file_path": 1, "start_time": 1, "status": 1, "program_title": 1, "duration_sec": 1}
        ).sort("start_time", -1).limit(10)
    )
    epg_count = database.epg_programs.count_documents({"channel_id": channel_id})
    return serialize(
        {
            "channel": channel_display(channel),
            "streams": channel_stream_options(channel_id),
            "recent_recordings": recordings,
            "epg": {
                "matched": channel.get("epg_source") == "xmltv",
                "program_count": epg_count,
            },
        }
    )


def _channel_name_map(channels: list[dict]) -> dict[str, str]:
    return {row["channel_id"]: (row.get("name_override") or row.get("name") or row["channel_id"]) for row in channels}


def _public_source(row: dict, channel_names: dict[str, str]) -> dict:
    channel_id = row.get("channel_id")
    return {
        **source_public(row),
        "name": row.get("label") or urlparse(row.get("url") or "").netloc,
        "source_type": "seed" if row.get("origin") == "seed" else "custom",
        "channel_name": channel_names.get(channel_id) if channel_id else None,
    }


def _source_group(row: dict) -> dict[str, str]:
    """Group a source under the provider/batch it came from."""
    return source_group(row)


@app.get("/api/sources")
def sources() -> dict:
    """Channel-grouped source list for the management page."""
    channels = list(
        database.channels.find(
            {},
            {
                "channel_id": 1,
                "name": 1,
                "name_override": 1,
                "m3u_url": 1,
                "preferred_source_id": 1,
                "active_source_id": 1,
                "source_policy": 1,
            },
        ).sort("channel_id", 1)
    )
    channel_names = _channel_name_map(channels)
    rows: list[dict] = []
    for channel in channels:
        payload = store.payload_for_channel(database, channel)
        for row in payload["sources"]:
            rows.append(
                {
                    **_public_source(row, channel_names),
                    "name": row.get("label") or urlparse(row.get("url") or "").netloc,
                    "channel_name": channel_names.get(channel["channel_id"]),
                    "current": row.get("current", False),
                    "preferred": row.get("preferred", False),
                    "policy": payload["policy"],
                    "group": _source_group(row),
                }
            )
    unbound = [
        {**_public_source(row, channel_names), "current": False, "preferred": False, "group": _source_group(row)}
        for row in store.unbound_sources(database)
    ]
    groups: dict[str, dict] = {}
    for row in rows:
        group = row["group"]
        entry = groups.setdefault(
            group["key"],
            {"key": group["key"], "label": group["label"], "origin": group["origin"], "source_count": 0, "channel_ids": set()},
        )
        entry["source_count"] += 1
        entry["channel_ids"].add(row.get("channel_id"))
    group_rows = [
        {**entry, "channel_count": len(entry["channel_ids"]), "channel_ids": sorted(entry["channel_ids"])}
        for entry in groups.values()
    ]
    group_rows.sort(key=lambda item: (-item["source_count"], item["label"]))
    latest_sync = database.channels.find_one(sort=[("updated_at", -1)])
    return serialize(
        {
            "m3u_summary": {
                "source": "M3U 同步 + 用户自定义",
                "last_sync_at": (latest_sync or {}).get("updated_at"),
                "seed_stream_count": sum(1 for row in rows if row.get("origin") == "seed"),
            },
            "groups": group_rows,
            "sources": rows + unbound,
            "unbound": unbound,
        }
    )


@app.post("/api/sources", status_code=201)
def create_source(payload: SourceCreate) -> dict:
    existing = store.duplicate_url(database, payload.channel_id, payload.url)
    if existing:
        raise HTTPException(status_code=409, detail="该频道已存在相同地址的直播源")
    document = store.create_source(
        database,
        channel_id=payload.channel_id,
        url=payload.url,
        label=payload.name,
        note=payload.note,
        enabled=payload.enabled,
        origin="custom",
        provider="手动添加",
    )
    if payload.set_preferred and payload.channel_id:
        store.set_preferred(database, payload.channel_id, document["source_id"])
        document = database.sources.find_one({"source_id": document["source_id"]}) or document
    return serialize(source_public(document))


@app.get("/api/sources/batches")
def list_source_batches() -> dict:
    """Global source batch overview and catchup binding summary across all pages."""
    channels = list(
        database.channels.find(
            {},
            {
                "channel_id": 1,
                "preferred_source_id": 1,
                "active_source_id": 1,
                "catchup": 1,
                "updated_at": 1,
            },
        )
    )
    preferred_ids = {ch.get("preferred_source_id") for ch in channels if ch.get("preferred_source_id")}
    sources_rows = list(
        database.sources.find(
            {},
            {
                "source_id": 1,
                "channel_id": 1,
                "provider": 1,
                "origin": 1,
                "kind": 1,
                "enabled": 1,
                "created_at": 1,
            },
        )
    )
    groups: dict[str, dict[str, Any]] = {}
    unbound_count = 0
    for row in sources_rows:
        if not row.get("channel_id"):
            unbound_count += 1
        grp = _source_group(row)
        entry = groups.setdefault(
            grp["key"],
            {
                "key": grp["key"],
                "label": grp["label"],
                "origin": grp["origin"],
                "source_count": 0,
                "enabled_count": 0,
                "preferred_count": 0,
                "channel_ids": set(),
                "has_seed": False,
                "latest_created_at": None,
            },
        )
        entry["source_count"] += 1
        if row.get("enabled", True):
            entry["enabled_count"] += 1
        if row.get("source_id") in preferred_ids:
            entry["preferred_count"] += 1
        if row.get("channel_id"):
            entry["channel_ids"].add(row["channel_id"])
        if row.get("origin") == "seed":
            entry["has_seed"] = True
        created_at = row.get("created_at")
        if isinstance(created_at, datetime) and (
            entry["latest_created_at"] is None or created_at > entry["latest_created_at"]
        ):
            entry["latest_created_at"] = created_at

    batch_rows = [
        {
            "key": item["key"],
            "label": item["label"],
            "origin": item["origin"],
            "source_count": item["source_count"],
            "enabled_count": item["enabled_count"],
            "preferred_count": item["preferred_count"],
            "channel_count": len(item["channel_ids"]),
            "deletable": not item["has_seed"],
            "latest_created_at": item["latest_created_at"],
        }
        for item in groups.values()
    ]
    batch_rows.sort(key=lambda item: (-item["preferred_count"], -item["source_count"], item["label"]))

    catchup_batches: dict[str, dict[str, Any]] = {}
    catchup_enabled = 0
    catchup_expired = 0
    for ch in channels:
        cu = ch.get("catchup")
        if not isinstance(cu, dict) or not cu.get("enabled"):
            continue
        catchup_enabled += 1
        expired = cu.get("health") == "auth_expired"
        if expired:
            catchup_expired += 1
        bname = (cu.get("batch_name") or "").strip() or "手动/未命名回放源"
        b = catchup_batches.setdefault(
            bname,
            {
                "batch_name": bname,
                "channel_count": 0,
                "expired_count": 0,
                "days": int(cu.get("days") or 7),
                "mode": cu.get("mode") or "default",
                "auth_updated_at": None,
            },
        )
        b["channel_count"] += 1
        if expired:
            b["expired_count"] += 1
        ts = cu.get("auth_updated_at")
        if isinstance(ts, datetime) and (b["auth_updated_at"] is None or ts > b["auth_updated_at"]):
            b["auth_updated_at"] = ts

    latest_sync = database.channels.find_one(sort=[("updated_at", -1)])
    return serialize(
        {
            "batches": batch_rows,
            "total_sources": len(sources_rows),
            "total_channels": len(channels),
            "unbound_count": unbound_count,
            "last_sync_at": (latest_sync or {}).get("updated_at"),
            "catchup_summary": {
                "channels_enabled": catchup_enabled,
                "channels_auth_expired": catchup_expired,
                "batches": sorted(
                    catchup_batches.values(),
                    key=lambda item: (-item["channel_count"], item["batch_name"]),
                ),
            },
        }
    )


@app.post("/api/sources/batches/preferred")
def set_batch_preferred(payload: SourceBatchAction) -> dict:
    """Promote sources from a batch to locked preferred on every covered channel."""
    rows = list(database.sources.find(source_group_query(payload.batch_key)))
    if not rows:
        raise HTTPException(status_code=404, detail="未找到该来源批次")
    by_channel: dict[str, list[dict]] = {}
    for row in rows:
        cid = row.get("channel_id")
        if cid and row.get("enabled", True):
            by_channel.setdefault(cid, []).append(row)
    updated = 0
    for cid, candidates in by_channel.items():
        chosen = ordered_sources(candidates)[0]
        try:
            store.set_preferred(database, cid, chosen["source_id"])
            updated += 1
        except KeyError:
            continue
    return {"batch_key": payload.batch_key, "updated_channels": updated}


@app.post("/api/sources/batches/toggle")
def toggle_source_batch(payload: SourceBatchToggle) -> dict:
    """Enable or disable all sources in a batch and refresh channel mirrors."""
    query = source_group_query(payload.batch_key)
    rows = list(database.sources.find(query, {"channel_id": 1}))
    if not rows:
        raise HTTPException(status_code=404, detail="未找到该来源批次")
    now = datetime.now(UTC)
    res = database.sources.update_many(
        query,
        {"$set": {"enabled": payload.enabled, "updated_at": now}},
    )
    affected = {row["channel_id"] for row in rows if row.get("channel_id")}
    for cid in affected:
        ch = database.channels.find_one({"channel_id": cid})
        if ch:
            store.sync_channel_mirror(database, ch)
    return {
        "batch_key": payload.batch_key,
        "enabled": payload.enabled,
        "modified": res.modified_count,
        "affected_channels": len(affected),
    }


@app.post("/api/sources/batches/delete")
def delete_source_batch(payload: SourceBatchAction) -> dict:
    """Delete an entire non-seed source batch and promote remaining fallbacks cleanly."""
    query = source_group_query(payload.batch_key)
    rows = list(database.sources.find(query, {"source_id": 1, "channel_id": 1, "origin": 1}))
    if not rows:
        raise HTTPException(status_code=404, detail="未找到该来源批次")
    if any(row.get("origin") == "seed" for row in rows):
        raise HTTPException(status_code=409, detail="内置同步（IPTV-API）批次不可整批删除，请改用整批禁用")
    deleted_ids = {row["source_id"] for row in rows}
    affected = {row["channel_id"] for row in rows if row.get("channel_id")}
    res = database.sources.delete_many(query)
    for cid in affected:
        ch = database.channels.find_one({"channel_id": cid})
        if not ch:
            continue
        remaining = store.ordered_for_channel(database, cid)
        if ch.get("preferred_source_id") in deleted_ids or ch.get("active_source_id") in deleted_ids:
            if remaining:
                database.channels.update_one(
                    {"channel_id": cid},
                    {
                        "$set": {
                            "preferred_source_id": remaining[0]["source_id"],
                            "active_source_id": remaining[0]["source_id"],
                            "active_state": "primary",
                            "updated_at": datetime.now(UTC),
                        }
                    },
                )
            else:
                database.channels.update_one(
                    {"channel_id": cid},
                    {"$unset": {"preferred_source_id": "", "active_source_id": ""}},
                )
        store.sync_channel_mirror(database, database.channels.find_one({"channel_id": cid}))
    return {
        "batch_key": payload.batch_key,
        "deleted": res.deleted_count,
        "affected_channels": len(affected),
    }


@app.post("/api/sources/catchup/clear")
def clear_sources_catchup(payload: CatchupClearRequest) -> dict:
    """Clear catchup bindings for a named catchup batch or specified channels without touching live sources."""
    query: dict[str, Any] = {"catchup.enabled": True}
    if payload.channel_ids:
        query["channel_id"] = {"$in": list(payload.channel_ids)}
    elif payload.batch_name:
        if payload.batch_name == "手动/未命名回放源":
            query["$or"] = [
                {"catchup.batch_name": None},
                {"catchup.batch_name": ""},
                {"catchup.batch_name": {"$exists": False}},
            ]
        else:
            query["catchup.batch_name"] = payload.batch_name
    res = database.channels.update_many(
        query,
        {"$unset": {"catchup": ""}, "$set": {"updated_at": datetime.now(UTC)}},
    )
    return {"cleared": res.modified_count, "batch_name": payload.batch_name}


@app.patch("/api/sources/{source_id}")
def update_source(source_id: str, payload: SourceUpdate) -> dict:
    update = payload.model_dump(exclude_unset=True)
    if not update:
        raise HTTPException(status_code=422, detail="没有提供可更新的直播源字段")
    if update.get("name") is not None:
        update["label"] = update.pop("name")
    channel_id = update.get("channel_id", "__unchanged__")
    try:
        if channel_id is not None and channel_id != "__unchanged__":
            result = store.bind_source(database, source_id, channel_id)
        else:
            update.pop("channel_id", None)
            result = store.update_source(database, source_id, update)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return serialize(source_public(result))


@app.delete("/api/sources/{source_id}", status_code=204, response_class=Response)
def delete_source(source_id: str) -> Response:
    try:
        deleted = store.delete_source(database, source_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="直播源不存在")
    return Response(status_code=204)


@app.post("/api/sources/{source_id}/preferred")
def prefer_source(source_id: str) -> dict:
    row = database.sources.find_one({"source_id": source_id})
    if not row or not row.get("channel_id"):
        raise HTTPException(status_code=404, detail="直播源未绑定频道")
    try:
        channel = store.set_preferred(database, row["channel_id"], source_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return serialize(store.payload_for_channel(database, channel))


@app.post("/api/sources/{source_id}/activate")
def activate_source(source_id: str, payload: SourceActivation) -> dict:
    row = database.sources.find_one({"source_id": source_id})
    if not row or not row.get("channel_id"):
        raise HTTPException(status_code=404, detail="直播源未绑定频道")
    try:
        channel = store.activate(
            database,
            row["channel_id"],
            source_id,
            temporary=payload.mode == "temporary",
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return serialize(store.payload_for_channel(database, channel))


@app.post("/api/sources/reorder")
def reorder_sources(payload: SourceReorder) -> dict:
    store.reorder(database, payload.channel_id, payload.source_ids)
    channel = database.channels.find_one({"channel_id": payload.channel_id})
    if not channel:
        raise HTTPException(status_code=404, detail="频道不存在")
    return serialize(store.payload_for_channel(database, channel))


@app.post("/api/sources/import")
def import_sources(payload: SourceImportRequest) -> dict:
    """Import an M3U/TXT file or URL as backup live, preferred live, new channels, or catchup-only templates."""
    match = tuple(payload.match)
    try:
        kwargs = {
            "source": payload.source,
            "content": payload.content,
            "filename": payload.filename,
            "batch_name": payload.batch_name,
            "match": match,
            "import_mode": payload.import_mode,
            "create_missing_channels": payload.create_missing_channels,
        }
        if payload.dry_run:
            return serialize(preview_import(database, **kwargs))
        return serialize(apply_import(database, **kwargs))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=422, detail=f"无法读取 M3U：{redact_urls_in_text(str(exc))}") from exc
    except OSError as exc:
        raise HTTPException(status_code=422, detail=f"无法读取 M3U：{redact_urls_in_text(str(exc))}") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=redact_urls_in_text(str(exc))) from exc


@app.post("/api/sources/catchup/refresh-auth")
def refresh_sources_catchup_auth(payload: CatchupRefreshAuthRequest) -> dict:
    """Bulk-refresh catchup authentication query parameters and clear auth_expired state."""
    try:
        result = refresh_catchup_auth(
            database,
            param_name=payload.param_name,
            param_value=payload.param_value,
            sample_url=payload.sample_url,
            channel_ids=payload.channel_ids,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return serialize(result)


async def _probe_source(url: str) -> dict:
    """Probe an HLS source: fetch playlist + first media segment, return status/size/elapsed."""
    if live_http_client is None:
        raise HTTPException(status_code=503, detail="直播代理尚未就绪")
    started = time_module.perf_counter()
    try:
        upstream = await open_live_response(live_http_client, url)
        status = upstream.status_code
        if response_is_playlist(upstream):
            content = await read_live_response(upstream)
            text = content.decode("utf-8", errors="replace")
            segment_url = None
            for raw in text.splitlines():
                line = raw.strip()
                if line and not line.startswith("#"):
                    segment_url = urljoin(str(upstream.url), line)
                    break
            first_segment: dict[str, Any] | None = None
            if segment_url:
                segment_started = time_module.perf_counter()
                try:
                    seg = await open_live_response(live_http_client, segment_url)
                    seg_bytes = len(await read_live_response(seg))
                    first_segment = {
                        "status": seg.status_code,
                        "size_bytes": seg_bytes,
                        "elapsed_ms": int((time_module.perf_counter() - segment_started) * 1000),
                    }
                except LiveProxyError as exc:
                    first_segment = {"error": str(exc)}
            return {
                "ok": status == 200,
                "status": status,
                "content_type": upstream.headers.get("content-type", ""),
                "elapsed_ms": int((time_module.perf_counter() - started) * 1000),
                "first_segment": first_segment,
            }
        return {
            "ok": status == 200,
            "status": status,
            "content_type": upstream.headers.get("content-type", ""),
            "elapsed_ms": int((time_module.perf_counter() - started) * 1000),
            "first_segment": None,
        }
    except LiveProxyError as exc:
        return {
            "ok": False,
            "status": getattr(exc, "status_code", None),
            "error": str(exc),
            "elapsed_ms": int((time_module.perf_counter() - started) * 1000),
        }


@app.post("/api/sources/test")
async def test_source(payload: SourceTestRequest) -> dict:
    target_url = (payload.url or "").strip()
    if payload.source_id:
        row = database.sources.find_one({"source_id": payload.source_id})
        if not row:
            raise HTTPException(status_code=404, detail="直播源不存在")
        target_url = str(row.get("url") or "")
    if not target_url:
        raise HTTPException(status_code=422, detail="待测线路地址为空")
    result = await _probe_source(target_url)
    if result.get("error"):
        result["error"] = redact_urls_in_text(result["error"])
    return result


def channel_stream_options(channel_id: str) -> dict:
    channel = database.channels.find_one({"channel_id": channel_id})
    if not channel:
        raise HTTPException(status_code=404, detail="频道不存在")
    payload = store.payload_for_channel(database, channel)
    # Legacy fields kept for clients that still render an index-based picker.
    candidates = [row.get("url") for row in payload["sources"]]
    active = payload.get("active_source_id")
    payload["candidates"] = [
        {
            "index": index,
            "source_id": row.get("source_id"),
            "host": urlparse(row.get("url") or "").netloc,
            "current": row.get("source_id") == active,
            "quality": row.get("quality"),
            "kind": row.get("kind"),
            "locked": row.get("locked"),
            "enabled": row.get("enabled"),
            "url": row.get("url"),
        }
        for index, row in enumerate(payload["sources"])
    ]
    payload["current_index"] = next(
        (index for index, row in enumerate(payload["sources"]) if row.get("source_id") == active),
        None,
    )
    payload["manual"] = {"policy": payload["policy"]} if payload["policy"] == "manual" else None
    payload["candidates_urls"] = candidates
    return serialize(payload)


@app.get("/api/channels/{channel_id}/streams")
def channel_streams(channel_id: str) -> dict:
    return channel_stream_options(channel_id)


@app.post("/api/channels/{channel_id}/source")
def select_channel_source(channel_id: str, payload: ChannelSourceSelection) -> dict:
    channel = database.channels.find_one({"channel_id": channel_id})
    if not channel:
        raise HTTPException(status_code=404, detail="频道不存在")
    try:
        updated = store.activate(
            database, channel_id, payload.source_id, temporary=payload.mode == "temporary"
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return serialize(store.payload_for_channel(database, updated))


@app.post("/api/channels/{channel_id}/stream")
def select_channel_stream(channel_id: str, payload: StreamSelection) -> dict:
    """Legacy index-based picker; translates to a source_id selection."""
    channel = database.channels.find_one({"channel_id": channel_id})
    if not channel:
        raise HTTPException(status_code=404, detail="频道不存在")
    payload_sources = store.payload_for_channel(database, channel)["sources"]
    if payload.index is None:
        return serialize(store.payload_for_channel(database, channel))
    if payload.index < 0 or payload.index >= len(payload_sources):
        raise HTTPException(status_code=400, detail="直播线路序号超出范围")
    store.activate(
        database,
        channel_id,
        payload_sources[payload.index]["source_id"],
        temporary=True,
    )
    return channel_stream_options(channel_id)


async def _probe_live_url(url: str) -> None:
    """Raise when an upstream cannot serve a usable live stream."""
    if live_http_client is None:
        raise LiveProxyError("直播代理尚未就绪")
    upstream = await open_live_response(live_http_client, url)
    if not response_is_playlist(upstream):
        await upstream.aclose()
        return
    content = await read_live_response(upstream)
    if not content.lstrip().startswith(b"#EXTM3U"):
        raise LiveProxyError("上游直播源返回了无效的 HLS 播放列表")


async def live_response(url: str, *, token_lifetime_seconds: int | None = None) -> Response:
    if live_http_client is None:
        raise HTTPException(status_code=503, detail="直播代理尚未就绪")
    live_http_client.timeout = httpx.Timeout(float(media_settings()["live_proxy_timeout_seconds"]))
    try:
        upstream = await open_live_response(live_http_client, url)
    except LiveProxyError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return await build_live_response(upstream, token_lifetime_seconds=token_lifetime_seconds)


async def build_live_response(upstream, *, token_lifetime_seconds: int | None = None) -> Response:
    """Proxy an already-opened upstream into a browser-safe response."""
    media_type = live_media_type(upstream)
    if response_is_playlist(upstream):
        try:
            content = await read_live_response(upstream)
        except LiveProxyError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        if not content.lstrip().startswith(b"#EXTM3U"):
            raise HTTPException(status_code=502, detail="上游直播源返回了无效的 HLS 播放列表")
        signer = refresh_live_signer()
        manifest_text = content.decode("utf-8", errors="replace")
        effective_lifetime = token_lifetime_seconds
        if is_vod_playlist(manifest_text):
            vod_ttl = max(CATCHUP_TOKEN_MIN_LIFETIME_SECONDS, signer.lifetime_seconds)
            effective_lifetime = max(effective_lifetime or 0, vod_ttl)
        rewritten = rewrite_hls_manifest(
            manifest_text,
            str(upstream.url),
            signer,
            lifetime_seconds=effective_lifetime,
        ).encode()
        return Response(
            content=rewritten,
            media_type="application/vnd.apple.mpegurl",
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    async def stream_upstream():
        try:
            async for chunk in upstream.aiter_raw(256 * 1024):
                yield chunk
        finally:
            await upstream.aclose()

    headers = {"Cache-Control": "private, max-age=30", "X-Content-Type-Options": "nosniff"}
    if upstream.headers.get("content-length"):
        headers["Content-Length"] = upstream.headers["content-length"]
    return StreamingResponse(stream_upstream(), media_type=media_type, headers=headers)


def normalized_live_manifest(channel_id: str) -> Response | None:
    cfg = live_normalize_settings()
    if channel_id not in normalized_channel_ids():
        return None
    directory = channel_cache_directory(normalized_live_root, channel_id)
    manifest = directory / "index.m3u8"
    stale_seconds = max(30, int(cfg["stale_seconds"]))
    if (
        not manifest.is_file()
        or datetime.now().timestamp() - manifest.stat().st_mtime > stale_seconds
    ):
        return None
    lines = []
    for raw_line in manifest.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if line and not line.startswith("#"):
            filename = Path(line).name
            line = f"/api/channels/{channel_id}/normalized/{filename}"
        lines.append(line)
    return Response(
        content=("\n".join(lines) + "\n").encode(),
        media_type="application/vnd.apple.mpegurl",
        headers={"Cache-Control": "no-store", "X-Live-Mode": "normalized"},
    )


@app.get("/api/channels/{channel_id}/live")
async def watch_live_channel(channel_id: str) -> Response:
    channel = enabled_channel(channel_id)
    normalized = normalized_live_manifest(channel_id)
    if normalized is not None:
        return normalized

    rows = resolver.sources_for(database, channel)
    if not rows:
        # Legacy channel without migrated sources: behave exactly as before.
        return await live_response(channel["m3u_url"])

    candidates = resolver.candidates(database, channel)
    if not candidates:
        raise HTTPException(status_code=502, detail="该频道没有启用的直播源")

    preferred_id = (
        channel.get("preferred_source_id")
        or channel.get("active_source_id")
        or (candidates[0].get("source_id") if candidates else None)
    )
    if channel.get("active_state") == "fallback" and resolver.retry_due(channel, database):
        resolver.mark_retry_probe(database, channel)

    if live_http_client is not None:
        live_http_client.timeout = httpx.Timeout(float(media_settings()["live_proxy_timeout_seconds"]))
    last_error: Exception | None = None
    for source in candidates:
        try:
            upstream = await open_live_response(live_http_client, source["url"])
        except LiveProxyError as exc:
            last_error = exc
            resolver.record_failure(database, source, str(exc))
            logger.warning(
                "live source unavailable channel=%s source=%s error=%s",
                channel_id,
                source.get("source_id"),
                exc,
            )
            continue
        try:
            response = await build_live_response(upstream)
        except HTTPException as exc:
            last_error = exc
            resolver.record_failure(database, source, str(exc.detail))
            logger.warning(
                "live source rejected channel=%s source=%s detail=%s",
                channel_id,
                source.get("source_id"),
                exc.detail,
            )
            continue
        resolver.record_success(database, source)
        is_preferred = source.get("source_id") == preferred_id
        if not is_preferred:
            resolver.mark_active(database, channel, source, "fallback")
        elif channel.get("active_source_id") != source.get("source_id") or channel.get("active_state") != "primary":
            resolver.mark_active(database, channel, source, "primary")
        response.headers["X-IPTV-Source-Id"] = source.get("source_id") or ""
        response.headers["X-IPTV-Source-State"] = "primary" if is_preferred else "fallback"
        return response

    detail = str(last_error) if last_error else "所有直播源均不可用"
    raise HTTPException(status_code=502, detail=detail)


@app.get("/api/channels/{channel_id}/normalized/{filename}")
def normalized_live_segment(channel_id: str, filename: str) -> Response:
    if channel_id not in normalized_channel_ids() or Path(filename).name != filename:
        raise HTTPException(status_code=404, detail="规范化直播分片不存在")
    if not filename.endswith(".ts"):
        raise HTTPException(status_code=404, detail="规范化直播分片不存在")
    path = channel_cache_directory(normalized_live_root, channel_id) / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="规范化直播分片不存在")
    return FileResponse(
        path,
        media_type="video/mp2t",
        headers={"Cache-Control": "private, max-age=20", "X-Live-Mode": "normalized"},
    )


@app.get("/api/live/proxy/{token}")
async def proxy_live_asset(token: str) -> Response:
    signer = refresh_live_signer()
    try:
        url, expires = signer.verify_with_expiry(token)
    except LiveProxyError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    remaining = expires - int(datetime.now(UTC).timestamp())
    # Preserve long-lived VOD/catchup token TTL across Master -> Media playlist hops.
    inherited_lifetime = (
        max(CATCHUP_TOKEN_MIN_LIFETIME_SECONDS, signer.lifetime_seconds)
        if remaining > signer.lifetime_seconds * 2
        else None
    )
    return await live_response(url, token_lifetime_seconds=inherited_lifetime)


def local_day_window(target_date: date) -> tuple[datetime, datetime]:
    local_tz = ZoneInfo(os.getenv("TZ", "Asia/Shanghai"))
    local_start = datetime.combine(target_date, time.min, tzinfo=local_tz)
    return local_start.astimezone(UTC), (local_start + timedelta(days=1)).astimezone(UTC)


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _enrich_epg_programs(rows: list[dict]) -> list[dict]:
    """Attach catchup availability and existing recording/summary state to EPG rows."""
    if not rows:
        return rows
    now = datetime.now(UTC)
    catchup_cfg = load_catchup(database)
    global_enabled = bool(catchup_cfg.get("enabled", True))

    channel_ids = list({row.get("channel_id") for row in rows if row.get("channel_id")})
    channels_by_id = {
        ch["channel_id"]: ch
        for ch in database.channels.find(
            {"channel_id": {"$in": channel_ids}},
            {"channel_id": 1, "catchup": 1},
        )
    }

    start_times = [row["start_time"] for row in rows if isinstance(row.get("start_time"), datetime)]
    rec_by_key: dict[tuple[str, datetime], dict] = {}
    if start_times:
        min_start = min(start_times)
        max_start = max(start_times)
        recordings = list(
            database.recordings.find(
                {
                    "channel_id": {"$in": channel_ids},
                    "start_time": {"$gte": min_start, "$lte": max_start},
                    "status": {"$ne": "cancelled"},
                },
                {
                    "_id": 1,
                    "channel_id": 1,
                    "start_time": 1,
                    "status": 1,
                    "capture_mode": 1,
                    "created_at": 1,
                },
            ).sort("created_at", -1)
        )
        for rec in recordings:
            st = rec.get("start_time")
            if isinstance(st, datetime):
                key = (rec["channel_id"], _ensure_utc(st))
                # Keep the most recent non-cancelled recording (preferring non-failed over failed).
                existing = rec_by_key.get(key)
                if existing is None or (existing.get("status") == "failed" and rec.get("status") != "failed"):
                    rec_by_key[key] = rec

    rec_ids = [rec["_id"] for rec in rec_by_key.values()]
    summary_by_rec: dict[Any, str] = {}
    if rec_ids:
        for s in database.summaries.find(
            {
                "recording_id": {"$in": rec_ids},
                "ready_for_push": {"$ne": False},
                "outdated": {"$ne": True},
            },
            {"_id": 1, "recording_id": 1},
        ):
            summary_by_rec[s["recording_id"]] = str(s["_id"])

    enriched: list[dict] = []
    for row in rows:
        item = dict(row)
        ch = channels_by_id.get(item.get("channel_id") or "")
        ch_catchup = (ch or {}).get("catchup") if isinstance((ch or {}).get("catchup"), dict) else None
        enabled = bool(global_enabled and ch_catchup and ch_catchup.get("enabled"))
        days = int(ch_catchup.get("days") or 7) if enabled else 0
        health = (ch_catchup.get("health") or "ok") if ch_catchup else None
        start_dt = _ensure_utc(item["start_time"]) if isinstance(item.get("start_time"), datetime) else None
        end_dt = _ensure_utc(item["end_time"]) if isinstance(item.get("end_time"), datetime) else None
        in_window = bool(
            enabled
            and health != "auth_expired"
            and start_dt is not None
            and start_dt <= now
            and start_dt >= now - timedelta(days=days)
        )
        ended = bool(end_dt is not None and end_dt <= now)
        rec = rec_by_key.get((item.get("channel_id") or "", start_dt)) if start_dt is not None else None
        summary_id = summary_by_rec.get(rec["_id"]) if rec else None
        item["catchup_available"] = in_window
        item["catchup_ended"] = ended
        item["catchup_days"] = days
        item["catchup_health"] = health
        item["recording_id"] = str(rec["_id"]) if rec else None
        item["recording_status"] = rec.get("status") if rec else None
        item["capture_mode"] = rec.get("capture_mode") if rec else None
        item["has_summary"] = bool(summary_id)
        item["summary_id"] = summary_id
        enriched.append(item)
    return enriched


@app.get("/api/epg")
def epg(channel: str, target_date: date = Query(alias="date")) -> list[dict]:
    start, end = local_day_window(target_date)
    query = {"channel_id": channel, "start_time": {"$gte": start, "$lt": end}}
    rows = list(database.epg_programs.find(query).sort("start_time", 1))
    return serialize(_enrich_epg_programs(rows))


@app.get("/api/epg/search")
def epg_search(
    q: str = Query(min_length=1),
    channel: str | None = None,
    limit: int = Query(50, ge=1, le=200),
) -> list[dict]:
    # MongoDB text indexes do not segment Chinese programme names into useful
    # substrings. At the household EPG scale a safe escaped regex provides the
    # expected "新闻" -> "新闻联播" behaviour for both Chinese and Latin text.
    pattern = {"$regex": re.escape(q.strip()), "$options": "i"}
    query: dict[str, Any] = {"$or": [{"title": pattern}, {"description": pattern}]}
    if channel:
        query["channel_id"] = channel
    rows = list(
        database.epg_programs.find(query)
        .sort("start_time", 1)
        .limit(limit)
    )
    return serialize(_enrich_epg_programs(rows))


def _resolve_catchup_channel(
    channel_id: str,
    start_utc: datetime,
    end_utc: datetime,
    *,
    allow_future: bool = False,
) -> tuple[dict, str]:
    """Validate catchup window & channel config, returning ``(channel, rendered_url)``."""
    cfg = load_catchup(database)
    if not cfg.get("enabled", True):
        raise HTTPException(status_code=503, detail="全局回放功能已关闭")
    if end_utc <= start_utc:
        raise HTTPException(status_code=422, detail="结束时间必须晚于开始时间")
    if end_utc - start_utc > timedelta(hours=6):
        raise HTTPException(status_code=422, detail="单次回放时段不能超过 6 小时")
    now = datetime.now(UTC)
    if not allow_future and start_utc > now:
        raise HTTPException(status_code=422, detail="节目尚未开始，无法回看")
    if allow_future and start_utc > now + timedelta(days=2):
        raise HTTPException(status_code=422, detail="回放采集开始时间过于超前")
    channel = database.channels.find_one({"channel_id": channel_id})
    if not channel:
        raise HTTPException(status_code=404, detail="频道不存在")
    catchup = channel.get("catchup")
    if not isinstance(catchup, dict) or not catchup.get("enabled"):
        raise HTTPException(status_code=422, detail="该频道未配置回放源")
    if catchup.get("health") == "auth_expired":
        raise HTTPException(status_code=409, detail="该频道回放鉴权已失效，请先在直播源页刷新回放鉴权参数")
    days = max(1, min(30, int(catchup.get("days") or 7)))
    if start_utc < now - timedelta(days=days):
        raise HTTPException(status_code=422, detail=f"所选时段超出该频道 {days} 天回放窗口")
    try:
        rendered = render_catchup_url(
            catchup,
            start_utc,
            end_utc,
            live_url=channel.get("m3u_url"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    allowed_hosts = channel_catchup_hosts(channel)
    live_host = url_host_key(channel.get("m3u_url"))
    if live_host and catchup.get("mode") in {"append", "shift", "flussonic"} and not catchup.get("base_url"):
        allowed_hosts.add(live_host)
    if not is_allowed_catchup_url(rendered, allowed_hosts):
        raise HTTPException(status_code=403, detail="渲染后的回放主机不在该频道已登记模板白名单内")
    return channel, rendered


def catchup_fallback_available(recording: dict) -> bool:
    """True when a purged recording can still be played via online catchup.

    Reuses the exact playback gate (``_resolve_catchup_channel``) so the frontend
    "playable" hint never disagrees with ``/api/catchup/play`` (window, <=6h,
    template params, host whitelist, auth health).
    """
    if recording.get("media_state") != "purged":
        return False
    start = recording.get("start_time")
    end = recording.get("end_time")
    if not isinstance(start, datetime) or not isinstance(end, datetime):
        return False
    try:
        _resolve_catchup_channel(
            recording.get("channel_id"), _ensure_utc(start), _ensure_utc(end), allow_future=False
        )
    except HTTPException:
        return False
    return True


@app.get("/api/catchup/play")
def play_catchup(
    channel_id: str = Query(min_length=1, max_length=100),
    start_time: datetime = Query(...),
    end_time: datetime = Query(...),
) -> dict:
    """Return a signed same-origin HLS proxy URL for zero-disk catchup playback."""
    start_utc = _ensure_utc(start_time)
    end_utc = _ensure_utc(end_time)
    _channel, rendered = _resolve_catchup_channel(channel_id, start_utc, end_utc, allow_future=False)
    signer = refresh_live_signer()
    catchup_ttl = max(CATCHUP_TOKEN_MIN_LIFETIME_SECONDS, signer.lifetime_seconds)
    token = signer.sign(rendered, lifetime_seconds=catchup_ttl)
    return {
        "proxy_url": f"/api/live/proxy/{token}",
        "channel_id": channel_id,
        "start_time": start_utc.isoformat(),
        "end_time": end_utc.isoformat(),
        "mode": "catchup",
    }


@app.post("/api/catchup/recordings", status_code=201)
def create_catchup_recording(payload: CatchupRecordingCreate) -> dict:
    """Enqueue an idempotent fast-catchup recording task (outputs standard .ts for ASR/OCR/LLM)."""
    start_utc = _ensure_utc(payload.start_time)
    end_utc = _ensure_utc(payload.end_time)
    channel, _rendered = _resolve_catchup_channel(
        payload.channel_id,
        start_utc,
        end_utc,
        allow_future=True,
    )
    now = datetime.now(UTC)
    cfg = load_catchup(database)
    settle_seconds = max(0, int(cfg.get("settle_seconds", 120)))
    eligible_at = max(now, end_utc + timedelta(seconds=settle_seconds))

    existing = database.recordings.find_one(
        {
            "channel_id": payload.channel_id,
            "start_time": start_utc,
            "status": {"$ne": "cancelled"},
        },
        sort=[("created_at", -1)],
    )
    if existing:
        if existing.get("status") != "failed":
            return serialize({**existing, "deduplicated": True})
        # Re-enqueue previously failed recording in catchup mode.
        database.recordings.update_one(
            {"_id": existing["_id"]},
            {
                "$set": {
                    "status": "queued",
                    "capture_mode": "catchup",
                    "end_time": end_utc,
                    "scheduled_start": start_utc,
                    "scheduled_end": end_utc,
                    "eligible_at": eligible_at,
                    "retry_count": 0,
                    "last_error": None,
                    "next_attempt_at": None,
                    "claimed_by": None,
                    "claim_id": None,
                    "heartbeat_at": None,
                    "updated_at": now,
                }
            },
        )
        refreshed = database.recordings.find_one({"_id": existing["_id"]})
        return serialize({**refreshed, "deduplicated": False, "retried": True})

    title = payload.program_title.strip()
    if not title:
        tz = ZoneInfo(normalize_timezone((channel.get("catchup") or {}).get("timezone")))
        local_s = start_utc.astimezone(tz).strftime("%m-%d %H:%M")
        local_e = end_utc.astimezone(tz).strftime("%H:%M")
        ch_name = channel.get("name_override") or channel.get("name") or payload.channel_id
        title = f"{ch_name} 回放 {local_s}–{local_e}"

    encode_setting = recording_encoding.load_settings(database)
    document = {
        "channel_id": payload.channel_id,
        "program_title": title,
        "start_time": start_utc,
        "end_time": end_utc,
        "scheduled_start": start_utc,
        "scheduled_end": end_utc,
        "capture_mode": "catchup",
        "eligible_at": eligible_at,
        "status": "queued",
        "retry_count": 0,
        "asr_enabled": payload.asr_enabled,
        "live_asr_enabled": False,
        "asr_model": payload.asr_model,
        "llm_enabled": payload.llm_enabled,
        "push_enabled": payload.push_enabled,
        "auto_bookmark": False,
        "manual": True,
        "created_at": now,
        "encode_status": "pending" if encode_setting["enabled"] else "disabled",
        "encode_retry_count": 0,
        "next_encode_attempt_at": None,
    }
    result = database.recordings.insert_one(document)
    created = database.recordings.find_one({"_id": result.inserted_id})
    return serialize({**created, "deduplicated": False})


@app.get("/api/summaries/latest")
def latest_summaries(limit: int = Query(10, ge=1, le=100)) -> list[dict]:
    return serialize(list(database.summaries.find({"ready_for_push": {"$ne": False}, "outdated": {"$ne": True}}, {"embedding": 0}).sort("created_at", -1).limit(limit)))


@app.get("/api/summaries")
def summaries(target_date: date = Query(alias="date")) -> list[dict]:
    start, end = local_day_window(target_date)
    return serialize(
        list(database.summaries.find({"created_at": {"$gte": start, "$lt": end}, "ready_for_push": {"$ne": False}, "outdated": {"$ne": True}}, {"embedding": 0}))
    )


@app.get("/api/summaries/{summary_id}")
def summary_detail(summary_id: str) -> dict:
    summary = database.summaries.find_one({"_id": object_id(summary_id), "ready_for_push": {"$ne": False}, "outdated": {"$ne": True}}, {"embedding": 0})
    if not summary:
        raise HTTPException(status_code=404, detail="节目摘要不存在")
    transcript = database.transcripts.find_one({"_id": summary.get("transcript_id")}, {"embedding": 0})
    script = script_for_recording(display_script(database), transcript)
    extra: dict = {}
    if summary.get("recording_id"):
        rec = database.recordings.find_one(
            {"_id": summary["recording_id"]},
            {"duration_sec": 1, "status": 1, "file_path": 1, "recording_parts": 1,
             "media_state": 1, "channel_id": 1, "start_time": 1},
        )
        if rec:
            extra["recording_duration_sec"] = rec.get("duration_sec")
            purged = rec.get("media_state") == "purged"
            fallback = catchup_fallback_available(rec)
            extra["media_state"] = rec.get("media_state") or "available"
            extra["catchup_fallback_available"] = fallback
            extra["recording_playable"] = (
                fallback if purged
                else bool(rec.get("file_path") or rec.get("recording_parts"))
                and rec.get("status") not in {"queued", "recording"}
            )
    return serialize({**summary, **extra, "transcript": display_transcript(transcript, script)})


@app.get("/api/search")
def search(q: str = Query(min_length=1), vector: bool = False) -> dict:
    summary_rows = list(database.summaries.find({"$text": {"$search": q}, "ready_for_push": {"$ne": False}, "outdated": {"$ne": True}}, {"embedding": 0}).limit(30))
    transcript_rows = list(
        database.transcripts.find(
            {"full_text": {"$regex": re.escape(q), "$options": "i"}},
            {"embedding": 0, "segments": 0},
        ).limit(30)
    )
    vector_rows: list[dict] = []
    vector_note = "向量检索已从公开核心移除，当前只提供关键词搜索" if vector else None
    return serialize(
        {
            "summaries": summary_rows,
            "transcripts": transcript_rows,
            "vector_transcripts": vector_rows,
            "vector_requested": vector,
            "vector_note": vector_note,
        }
    )


def ensure_enabled_channel(channel_id: str) -> None:
    if not database.channels.find_one(
        {"channel_id": channel_id, "enabled": True, "disabled": {"$ne": True}, "m3u_url": {"$exists": True}}
    ):
        raise HTTPException(status_code=422, detail="所选频道不是已启用的直播频道")


@app.post("/api/subscriptions", status_code=201)
def create_subscription(payload: SubscriptionCreate) -> dict:
    from iptv_pilot.scheduler.planning import find_duplicate_subscription

    document = payload.model_dump()
    if document.get("channel_id"):
        ensure_enabled_channel(document["channel_id"])
    now = datetime.now(UTC)
    dup = find_duplicate_subscription(document, list(database.subscriptions.find({"enabled": True})), now)
    if dup:
        raise HTTPException(409, f"与已有启用订阅「{dup.get('name') or dup.get('_id')}」重复或时段高度重叠")
    document["created_at"] = now
    result = database.subscriptions.insert_one(document)
    return serialize(database.subscriptions.find_one({"_id": result.inserted_id}))


@app.get("/api/subscriptions")
def subscriptions() -> list[dict]:
    return serialize(list(database.subscriptions.find().sort("created_at", -1)))


@app.post("/api/subscriptions/preview")
def preview_subscription(payload: SubscriptionCreate):
    from iptv_pilot.scheduler.main import matches
    from iptv_pilot.scheduler.rules import occurrences

    now = datetime.now(UTC)
    end = now+timedelta(days=7)
    if payload.match_type == "channel_schedule":
        rows = list(occurrences(payload.model_dump(), now, end))[:10]
    else:
        query = {"start_time": {"$gte": now, "$lt": end}}
        if payload.channel_id:
            query["channel_id"] = payload.channel_id
        rows = []
        for programme in database.epg_programs.find(query, {"description": 1, "title": 1, "channel_id": 1, "start_time": 1, "end_time": 1}).sort("start_time", 1):
            if matches(payload.model_dump(), programme):
                rows.append(programme)
                if len(rows) == 10:
                    break
    return serialize({"items": rows, "timezone": payload.time_rule.timezone if payload.time_rule else "Asia/Shanghai",
                      "note": "夏令时跳过的当地时刻不执行，重复时刻仅执行第一次。" if payload.match_type == "channel_schedule" else "EPG 时刻匹配可能匹配多档相邻节目；无节目单请使用独立时段。"})


@app.get("/api/library/{kind}")
def library_page(kind: str, limit: int = Query(50, ge=1, le=100), cursor: str | None = None,
                 q: str = Query("", max_length=200), channel: str | None = Query(None, max_length=200),
                 status: str | None = Query(None, max_length=40), group: str | None = Query(None, max_length=120),
                 first: datetime | None = Query(None, alias="from"),
                 last: datetime | None = Query(None, alias="to"), order: Literal["asc", "desc"] = "desc"):
    from iptv_pilot.web.pagination import page

    if any(value is not None and value.tzinfo is None for value in (first, last)) or (first and last and first >= last):
        raise HTTPException(422, "日期范围须包含时区，且结束时间晚于开始时间")
    result = page(database, kind, limit=limit, cursor=cursor, q=q, channel=channel, status=status, group=group, first=first, last=last, order=order)
    rows = result["items"]
    if kind == "channels":
        counts = {r["_id"]: r["n"] for r in database.sources.aggregate([
            {"$match": {"channel_id": {"$in": [r["channel_id"] for r in rows]}}},
            {"$group": {"_id": "$channel_id", "n": {"$sum": 1}}}])}
        result["items"] = [{**channel_display(r), "stream_count": counts.get(r["channel_id"], 0),
                             "source_locked": bool(r.get("preferred_source_id")),
                             "epg_matched": r.get("epg_source") == "xmltv"} for r in rows]
        for row in result["items"]:
            row.pop("raw_m3u", None)
    elif kind == "sources":
        channels = list(database.channels.find({"channel_id": {"$in": list({r.get("channel_id") for r in rows})}},
            {"channel_id": 1, "name": 1, "name_override": 1, "preferred_source_id": 1, "active_source_id": 1, "source_policy": 1}))
        names, byid = _channel_name_map(channels), {c["channel_id"]: c for c in channels}
        result["items"] = [{**_public_source(r, names), "group": _source_group(r),
            "preferred": r["source_id"] == byid.get(r.get("channel_id"), {}).get("preferred_source_id"),
            "current": r["source_id"] == byid.get(r.get("channel_id"), {}).get("active_source_id")} for r in rows]
    elif kind == "bookmarks":
        for typ, coll in (("recording", "recordings"), ("summary", "summaries")):
            ids = [r["item_id"] for r in rows if r["item_type"] == typ]
            saved = {r["_id"]: r for r in database[coll].find({"_id": {"$in": ids}},
                {"program_title": 1, "summary_text": 1, "channel_id": 1, "recording_id": 1, "start_time": 1})}
            for row in rows:
                if row["item_type"] == typ:
                    row["saved_item"] = saved.get(row["item_id"])
    if kind in {"recordings", "summaries"}:
        typ = "recording" if kind == "recordings" else "summary"
        result["bookmarks"] = list(database.bookmarks.find({"user": "default", "item_type": typ,
            "item_id": {"$in": [r["_id"] for r in rows]}}))
    return serialize(result)


@app.get("/api/bookmarks/lookup")
def lookup_bookmark(item_type: Literal["recording", "summary"], item_id: str):
    return serialize(database.bookmarks.find_one({"user": "default", "item_type": item_type, "item_id": object_id(item_id)}))


class RecordingStatusLookup(BaseModel):
    ids: list[str] = Field(max_length=100)


@app.post("/api/recordings/status")
def recording_status_batch(payload: RecordingStatusLookup):
    return serialize(list(database.recordings.find({"_id": {"$in": [object_id(v) for v in payload.ids]}},
        {"program_title": 1, "channel_id": 1, "start_time": 1, "status": 1, "file_path": 1, "size_bytes": 1,
         "partial": 1, "missed_seconds": 1, "schedule_late_seconds": 1, "missing_head_seconds": 1,
         "padding_trimmed": 1, "window_conflicts": 1, "encode_status": 1, "encoded_size_bytes": 1,
         "original_size_bytes": 1, "epg_time_suspect": 1})))


@app.patch("/api/subscriptions/{subscription_id}")
def update_subscription(subscription_id: str, payload: SubscriptionUpdate) -> dict:
    current = database.subscriptions.find_one({"_id": object_id(subscription_id)})
    if not current:
        raise HTTPException(status_code=404, detail="订阅不存在")
    update = payload.model_dump(exclude_unset=True)
    if not update:
        raise HTTPException(status_code=422, detail="没有提供可更新的订阅字段")
    merged = {key: current.get(key) for key in SubscriptionCreate.model_fields}
    merged.update(update)
    validated = SubscriptionCreate.model_validate(merged).model_dump()
    update = {key: validated[key] for key in update}
    if update.get("channel_id"):
        ensure_enabled_channel(update["channel_id"])
    from iptv_pilot.scheduler.planning import find_duplicate_subscription

    now = datetime.now(UTC)
    others = list(database.subscriptions.find({"enabled": True, "_id": {"$ne": current["_id"]}}))
    dup = find_duplicate_subscription(validated, others, now)
    if dup:
        raise HTTPException(409, f"与已有启用订阅「{dup.get('name') or dup.get('_id')}」重复或时段高度重叠")
    update["updated_at"] = now
    result = database.subscriptions.find_one_and_update(
        {"_id": current["_id"]}, {"$set": update}, return_document=ReturnDocument.AFTER
    )
    return serialize(result)


@app.delete("/api/subscriptions/{subscription_id}", status_code=204, response_class=Response)
def delete_subscription(subscription_id: str) -> Response:
    result = database.subscriptions.update_one(
        {"_id": object_id(subscription_id)},
        {"$set": {"enabled": False, "updated_at": datetime.now(UTC)}},
    )
    if not result.matched_count:
        raise HTTPException(status_code=404, detail="订阅不存在")
    return Response(status_code=204)


@app.get("/api/recordings")
def recordings(status: str | None = None, limit: int = Query(100, ge=1, le=500)) -> list[dict]:
    query = {"status": status} if status else {}
    return serialize(list(database.recordings.find(query).sort("start_time", -1).limit(limit)))


@app.post("/api/recordings/manual", status_code=201)
def create_manual_recording(payload: ManualRecordingCreate) -> dict:
    ensure_enabled_channel(payload.channel_id)
    now = datetime.now(UTC)
    encode_setting = recording_encoding.load_settings(database)
    document = {
        "subscription_id": None,
        "channel_id": payload.channel_id,
        "program_title": payload.program_title,
        "start_time": now,
        "end_time": now + timedelta(seconds=payload.duration_sec),
        "scheduled_start": now,
        "scheduled_end": now + timedelta(seconds=payload.duration_sec),
        "window_seconds": payload.duration_sec,
        "status": "queued",
        "retry_count": 0,
        "asr_enabled": payload.asr_enabled,
        "live_asr_enabled": payload.live_asr_enabled,
        "asr_model": payload.asr_model,
        "llm_enabled": payload.llm_enabled,
        "push_enabled": payload.push_enabled,
        "auto_bookmark": False,
        "manual": True,
        "created_at": now,
        "encode_status": "pending" if encode_setting["enabled"] else "disabled",
        "encode_retry_count": 0,
        "next_encode_attempt_at": None,
    }
    result = database.recordings.insert_one(document)
    return serialize(database.recordings.find_one({"_id": result.inserted_id}))


@app.get("/api/recordings/{recording_id}")
def recording_detail(recording_id: str) -> dict:
    recording = database.recordings.find_one({"_id": object_id(recording_id)})
    if not recording:
        raise HTTPException(status_code=404, detail="录制任务不存在")
    transcript = database.transcripts.find_one(
        {"recording_id": recording["_id"]}, {"embedding": 0, "segments": 0}
    )
    if transcript:
        transcript["has_parts"] = bool(recording.get("recording_parts"))
    summary = database.summaries.find_one(
        {"recording_id": recording["_id"], "ready_for_push": {"$ne": False}, "outdated": {"$ne": True}}, {"embedding": 0}
    )
    events = []
    if summary:
        events = list(database.push_events.find({"summary_id": summary["_id"]}))
    from iptv_pilot.common.live import view
    from iptv_pilot.recorder.partials import coverage

    script = script_for_recording(display_script(database), transcript or recording)
    live = view(database, recording)
    live["text"] = display_text(live["text"], script)
    return serialize(
        {
            "recording": {
                **recording,
                "hls_vod": is_ts_media(recording.get("file_path")),
                "media_state": recording.get("media_state") or "available",
                "catchup_fallback_available": catchup_fallback_available(recording),
            },
            "transcript": display_transcript(transcript, script),
            "summary": summary,
            "push_events": events,
            "live": live,
            "coverage": coverage(recording) if recording.get("recording_parts") else None,
        }
    )


class TranscriptCorrection(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    expected_revision: int = Field(ge=0)
    notify: bool = False


@app.post("/api/recordings/{recording_id}/analysis/regenerate")
def regenerate_analysis(recording_id: str) -> dict:
    from iptv_pilot.llm.corrections import EditConflict, regenerate

    row = database.recordings.find_one({"_id": object_id(recording_id)})
    if not row:
        raise HTTPException(404, "录制任务不存在")
    try:
        return regenerate(database, row)
    except EditConflict as exc:
        raise HTTPException(409, "分析尚未完成，请稍后重试") from exc
    except KeyError as exc:
        raise HTTPException(404, "转写尚未完成") from exc


@app.get("/api/recordings/{recording_id}/transcript")
def transcript_segments(recording_id: str, offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=100), focus: str | None = None, q: str = Query("", max_length=200)) -> dict:
    from iptv_pilot.llm.traceable import identify

    rid = object_id(recording_id)
    row = database.recordings.find_one({"_id": rid})
    transcript = database.transcripts.find_one({"recording_id": rid}, {"embedding": 0})
    if not row or not transcript:
        raise HTTPException(404, "转写尚未完成或不存在")
    script = script_for_recording(display_script(database), transcript)
    segments = search_segments(identify(transcript.get("segments", [])), q, script)
    if focus:
        index = next((i for i, s in enumerate(segments) if s["id"] == focus), None)
        if index is not None:
            offset = (index//limit)*limit
    page = display_segments(segments[offset:offset+limit], script, editable=True)
    return serialize({"segments": page, "offset": offset, "total": len(segments),
                      "revision": transcript.get("revision", 0),
                      "editable": row.get("status") in {"asr_done", "summarized", "summary_failed"} and row.get("summary_state") != "finalizing"})


@app.get("/api/recordings/{recording_id}/transcript/subtitles")
def export_subtitles(recording_id: str, format: Literal["srt", "vtt"] = "srt", part_id: str | None = None):
    from iptv_pilot.llm.traceable import identify

    rid = object_id(recording_id)
    transcript = database.transcripts.find_one({"recording_id": rid})
    if not transcript:
        raise HTTPException(404, "转写尚未完成或不存在")
    segments = identify(transcript.get("segments", []))
    if part_id and not any(s["part_id"] == part_id for s in segments):
        raise HTTPException(404, "片段转写不存在")
    try:
        script = script_for_recording(display_script(database), transcript)
        body = subtitles(display_segments(segments, script), format, part_id)
    except ValueError as exc:
        raise HTTPException(409, "断流录像请按片段导出字幕，以保证时间同步") from exc
    suffix = "-part" if part_id else ""
    return Response(body, media_type="text/vtt" if format == "vtt" else "application/x-subrip",
                    headers={"Content-Disposition": f'attachment; filename="{rid}{suffix}.{format}"'})


@app.patch("/api/recordings/{recording_id}/transcript/segments/{segment_id}")
def correct_transcript(recording_id: str, segment_id: str, payload: TranscriptCorrection) -> dict:
    from iptv_pilot.llm.corrections import EditConflict, correct

    row = database.recordings.find_one({"_id": object_id(recording_id)})
    if not row:
        raise HTTPException(404, "录制任务不存在")
    try:
        return correct(database, row, segment_id, payload.text, payload.expected_revision, payload.notify)
    except EditConflict as exc:
        raise HTTPException(409, "文本版本或处理状态已变化，请刷新后重试") from exc
    except KeyError as exc:
        raise HTTPException(404, "转写段落不存在") from exc


@app.get("/api/recordings/{recording_id}/transcript/edits")
def transcript_edits(recording_id: str) -> list[dict]:
    return serialize(list(database.transcript_edits.find({"recording_id": object_id(recording_id)},
        {"old_summary": 0}).sort("created_at", -1).limit(50)))


@app.get("/api/recordings/{recording_id}/partial-transcripts")
def partial_transcripts(recording_id: str) -> list[dict]:
    from iptv_pilot.common.live import merge_chunks, segments_text

    rid = object_id(recording_id)
    row = database.recordings.find_one({"_id": rid})
    if not row:
        raise HTTPException(404, "录制任务不存在")
    result, seen = [], set()
    script = script_for_recording(display_script(database), row)
    for part in row.get("recording_parts", []):
        epoch = part.get("epoch")
        if not epoch or epoch in seen:
            continue
        seen.add(epoch)
        chunks = list(database.live_chunks.find({"recording_id": rid, "epoch": epoch,
            "lane": "draft", "state": "done"}, {"segments": 1}).sort("seq", 1))
        text = segments_text(merge_chunks(chunks))
        if text:
            result.append({"part_id": part["id"], "offset": part["offset"],
                           "text": display_text(text, script), "draft": True})
    return result


def sealed_part(recording_id, part_id):
    row = database.recordings.find_one({"_id": object_id(recording_id)})
    part = next((p for p in (row or {}).get("recording_parts", []) if p["id"] == part_id and p.get("sealed")), None)
    if not part:
        raise HTTPException(404, "已封口的录制片段不存在")
    return {**row, "file_path": part["path"], "status": "completed"}, part


@app.get("/api/recordings/{recording_id}/parts/{part_id}/play")
def play_part(recording_id: str, part_id: str, background_tasks: BackgroundTasks):
    row, part = sealed_part(recording_id, part_id)
    return playable_response(recording_id+"-"+part_id, row, background_tasks)


@app.get("/api/recordings/{recording_id}/parts/{part_id}/hls/index.m3u8")
def play_part_hls_manifest(recording_id: str, part_id: str):
    row, _ = sealed_part(recording_id, part_id)
    return hls_vod_manifest_response(recording_id + "-" + part_id, row)


@app.get("/api/recordings/{recording_id}/parts/{part_id}/hls/{segment}")
def play_part_hls_segment(recording_id: str, part_id: str, segment: str):
    row, _ = sealed_part(recording_id, part_id)
    return hls_vod_segment_response(recording_id + "-" + part_id, row, segment)


@app.get("/api/recordings/{recording_id}/parts/{part_id}/download")
def download_part(recording_id: str, part_id: str, background_tasks: BackgroundTasks):
    row, part = sealed_part(recording_id, part_id)
    return download_response(recording_id+"-"+part_id, row, background_tasks)


def media_recording(recording_id: str) -> dict:
    recording = database.recordings.find_one({"_id": object_id(recording_id)})
    if not recording:
        raise HTTPException(status_code=404, detail="录制任务不存在")
    if recording.get("status") in {"queued", "recording"}:
        raise HTTPException(status_code=409, detail="录制任务尚未完成")
    if recording.get("media_state") == "purged":
        raise HTTPException(
            status_code=410,
            detail="本地视频已按保留策略回收，转写与摘要仍永久可查；7 天内可自动切换在线回放。",
        )
    return recording


@app.get("/api/recordings/{recording_id}/play", response_class=FileResponse)
def play_recording(recording_id: str, background_tasks: BackgroundTasks) -> FileResponse:
    recording = media_recording(recording_id)
    return playable_response(recording_id, recording, background_tasks)


@app.get("/api/recordings/{recording_id}/hls/index.m3u8")
def play_recording_hls_manifest(recording_id: str):
    recording = media_recording(recording_id)
    return hls_vod_manifest_response(recording_id, recording)


@app.get("/api/recordings/{recording_id}/hls/{segment}")
def play_recording_hls_segment(recording_id: str, segment: str):
    recording = media_recording(recording_id)
    return hls_vod_segment_response(recording_id, recording, segment)


def hls_vod_manifest_response(recording_id: str, recording: dict) -> FileResponse:
    try:
        media = media_settings()
        manifest, is_complete = hls_vod_manager.ensure_manifest(
            database,
            recording_id,
            recording,
            Path(os.getenv("RECORDINGS_ROOT", "/data/recordings")),
            Path(os.getenv("MEDIA_CACHE_DIR", "/data/media-cache")),
            maximum_cache_bytes=int(media["cache_max_bytes"]),
            timeout_seconds=int(media["remux_timeout_seconds"]),
        )
    except (MediaNotFoundError, MediaPathError) as exc:
        raise HTTPException(status_code=404, detail="录制媒体不可用") from exc
    except MediaPreparationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except MediaBusy as exc:
        raise HTTPException(status_code=409, detail="媒体文件已更新，请重新打开播放") from exc
    cache_control = "private, max-age=300" if is_complete else "no-store"
    return FileResponse(
        manifest,
        media_type="application/vnd.apple.mpegurl",
        headers={"Cache-Control": cache_control},
    )


def hls_vod_segment_response(recording_id: str, recording: dict, segment: str) -> FileResponse:
    try:
        seg_path = hls_vod_manager.resolve_segment(
            recording_id,
            recording,
            Path(os.getenv("RECORDINGS_ROOT", "/data/recordings")),
            Path(os.getenv("MEDIA_CACHE_DIR", "/data/media-cache")),
            segment,
        )
    except (MediaNotFoundError, MediaPathError) as exc:
        raise HTTPException(status_code=404, detail="录像切片不可用") from exc
    return FileResponse(
        seg_path,
        media_type="video/mp2t",
        headers={"Cache-Control": "private, max-age=3600"},
    )


def playable_response(recording_id, recording, background_tasks):
    reader = None
    try:
        source = resolve_recording_file(recording, Path(os.getenv("RECORDINGS_ROOT", "/data/recordings")))
        reader = MediaReader(database, source)
        reader.__enter__()
        media = media_settings()
        asset = prepare_browser_media(
            recording_id,
            recording,
            Path(os.getenv("RECORDINGS_ROOT", "/data/recordings")),
            Path(os.getenv("MEDIA_CACHE_DIR", "/data/media-cache")),
            maximum_cache_bytes=int(media["cache_max_bytes"]),
            timeout_seconds=int(media["remux_timeout_seconds"]),
        )
    except MediaNotFoundError as exc:
        if reader:
            reader.close()
        raise HTTPException(status_code=404, detail="录制媒体不可用") from exc
    except MediaPathError as exc:
        if reader:
            reader.close()
        raise HTTPException(status_code=404, detail="录制媒体不可用") from exc
    except MediaPreparationError as exc:
        if reader:
            reader.close()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except MediaBusy as exc:
        raise HTTPException(409, "媒体文件已更新，请重新打开播放") from exc
    except Exception:
        if reader:
            reader.close()
        raise
    if asset.path == source:
        background_tasks.add_task(reader.close)
    else:
        reader.close()
    return FileResponse(
        asset.path,
        media_type=asset.media_type,
        filename=f"{recording_id}.mp4",
        content_disposition_type="inline",
        headers={"Cache-Control": "private, max-age=3600"},
        background=background_tasks,
    )


@app.get("/api/recordings/{recording_id}/download", response_class=FileResponse)
def download_recording(recording_id: str, background_tasks: BackgroundTasks) -> FileResponse:
    recording = media_recording(recording_id)
    return download_response(recording_id, recording, background_tasks)


def download_response(recording_id, recording, background_tasks):
    try:
        source = resolve_recording_file(
            recording, Path(os.getenv("RECORDINGS_ROOT", "/data/recordings"))
        )
    except (MediaNotFoundError, MediaPathError) as exc:
        raise HTTPException(status_code=404, detail="录制媒体不可用") from exc
    suffix = source.suffix.lower() or ".bin"
    reader = MediaReader(database, source)
    try:
        reader.__enter__()
    except MediaBusy as exc:
        raise HTTPException(409, "媒体文件已更新，请重新下载") from exc
    background_tasks.add_task(reader.close)
    return FileResponse(
        source,
        media_type=download_media_type(source),
        filename=f"{recording_id}{suffix}",
        content_disposition_type="attachment",
        background=background_tasks,
    )


@app.get("/api/push/events")
def push_events(limit: int = Query(100, ge=1, le=500)) -> list[dict]:
    return serialize(list(database.push_events.find().sort("updated_at", -1).limit(limit)))


def _live_buffer_profile() -> dict:
    row = database.settings.find_one({"key": "live_buffer_profile"})
    profile = (row or {}).get("value", LIVE_BUFFER_DEFAULT)
    if profile not in LIVE_BUFFER_PROFILES:
        profile = LIVE_BUFFER_DEFAULT
    return {
        "profile": profile,
        "profiles": {
            key: {"key": key, **value}
            for key, value in LIVE_BUFFER_PROFILES.items()
        },
        "default": LIVE_BUFFER_DEFAULT,
    }


@app.get("/api/settings/buffer")
def get_buffer_profile() -> dict:
    return serialize(_live_buffer_profile())


@app.patch("/api/settings/buffer")
def set_buffer_profile(payload: BufferProfileUpdate) -> dict:
    database.settings.update_one(
        {"key": "live_buffer_profile"},
        {"$set": {"value": payload.profile, "updated_at": datetime.now(UTC)}},
        upsert=True,
    )
    return serialize(_live_buffer_profile())


@app.get("/api/settings/push")
def get_push_config() -> dict:
    return serialize(push_settings.public_config(database))


@app.patch("/api/settings/push")
def set_push_config(payload: PushConfigUpdate) -> dict:
    try:
        return serialize(
            push_settings.save_config(
                database,
                payload.provider,
                payload.email.model_dump(),
                payload.web_base_url,
            )
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/settings/push/test")
def test_push_config() -> dict:
    config = push_settings.load_config(database)
    if config["provider"] != "email":
        raise HTTPException(status_code=422, detail="当前推送渠道不是邮箱")
    provider = EmailProvider(config["email"])
    try:
        provider.push_text(
            "IPTVPilot 测试邮件\n\n如果你收到这封邮件，说明推送配置可用。"
        )
    except Exception as exc:  # delivery errors are reported to the UI verbatim
        raise HTTPException(status_code=502, detail=f"发送失败：{exc}") from exc
    return {"ok": True, "recipient": config["email"].get("recipient", "")}


@app.get("/api/settings/recording")
def get_recording_encoding() -> dict:
    return serialize(recording_encoding.load_settings(database))


@app.patch("/api/settings/recording")
def set_recording_encoding(payload: RecordingEncodeUpdate) -> dict:
    return serialize(recording_encoding.save_settings(database, payload.model_dump(exclude_unset=True)))


class TranscriptDisplayUpdate(BaseModel):
    script: TranscriptScript


@app.get("/api/settings/transcript")
def get_transcript_display() -> dict:
    return {"script": display_script(database)}


@app.patch("/api/settings/transcript")
def set_transcript_display(payload: TranscriptDisplayUpdate) -> dict:
    database.settings.update_one({"_id": SCRIPT_SETTING}, {"$set": {
        "key": SCRIPT_SETTING, "value": payload.script, "updated_at": datetime.now(UTC),
    }}, upsert=True)
    return payload.model_dump()


@app.get("/api/settings/managed")
def get_managed_settings() -> dict:
    return serialize(public_all(database))


@app.patch("/api/settings/managed/{section}")
def set_managed_settings(section: str, payload: dict[str, Any]) -> dict:
    if section not in SECTIONS:
        raise HTTPException(404, "unknown settings section")
    _load, save, public = SECTIONS[section]
    try:
        save(database, payload if isinstance(payload, dict) else {})
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    return serialize(public(database))


@app.get("/api/system/status")
def system_status() -> dict:
    from iptv_pilot.common.runtime import pipeline_status
    from iptv_pilot.recorder.lifecycle import status_block as media_lifecycle_status

    running = list(
        database.recordings.find(
            {"status": "recording"},
            {
                "channel_id": 1,
                "program_title": 1,
                "capture_mode": 1,
                "claimed_by": 1,
                "claim_id": 1,
                "recording_started_at": 1,
                "heartbeat_at": 1,
                "source_id": 1,
            },
        )
    )
    now = datetime.now(UTC)
    epg_upcoming = database.epg_programs.count_documents(
        {"start_time": {"$gte": now, "$lte": now + timedelta(hours=24)}}
    )
    epg_latest = database.epg_programs.find_one(sort=[("start_time", -1)]) or {}
    catchup_cfg = load_catchup(database)
    latest_catchup = database.recordings.find_one(
        {"capture_mode": "catchup", "catchup_stats": {"$exists": True}},
        {"completed_at": 1, "catchup_stats": 1, "program_title": 1, "channel_id": 1},
        sort=[("completed_at", -1)],
    ) or {}
    catchup_stats = latest_catchup.get("catchup_stats") or {}
    return {
        "pipeline": serialize(pipeline_status(database, now)),
        "channels": database.channels.count_documents({"enabled": True, "disabled": {"$ne": True}, "m3u_url": {"$exists": True}}),
        "epg_programs": database.epg_programs.count_documents({}),
        "epg_upcoming_24h": epg_upcoming,
        "epg_latest_start": serialize(epg_latest.get("start_time")),
        "epg_status": "ok" if epg_upcoming else "stale",
        "subscriptions": database.subscriptions.count_documents({"enabled": True}),
        "recordings_by_status": {
            row["_id"]: row["count"]
            for row in database.recordings.aggregate(
                [{"$group": {"_id": "$status", "count": {"$sum": 1}}}]
            )
        },
        "recordings_running": len(running),
        "recordings_imminent": database.recordings.count_documents({
            "status": "queued", "capture_mode": {"$ne": "catchup"},
            "scheduled_start": {"$lte": now + timedelta(minutes=5)},
            "scheduled_end": {"$gte": now},
        }),
        "recordings_queued": database.recordings.count_documents(
            {"status": "queued", "capture_mode": {"$ne": "catchup"}, "scheduled_start": {"$lte": now}}
        ),
        "recording_workers": [
            {
                "worker_id": recording.get("claimed_by"),
                "claim_id": recording.get("claim_id"),
                "recording_id": str(recording["_id"]),
                "channel_id": recording.get("channel_id"),
                "program_title": recording.get("program_title"),
                "capture_mode": recording.get("capture_mode") or "live",
                "source_id": recording.get("source_id"),
                "started_at": serialize(recording.get("recording_started_at")),
                "heartbeat_at": serialize(recording.get("heartbeat_at")),
            }
            for recording in running
        ],
        "catchup": serialize(
            {
                "enabled": bool(catchup_cfg.get("enabled", True)),
                "channels_enabled": database.channels.count_documents({"catchup.enabled": True}),
                "channels_auth_expired": database.channels.count_documents(
                    {"catchup.enabled": True, "catchup.health": "auth_expired"}
                ),
                "queued": database.recordings.count_documents({"capture_mode": "catchup", "status": "queued"}),
                "running": database.recordings.count_documents({"capture_mode": "catchup", "status": "recording"}),
                "failed": database.recordings.count_documents({"capture_mode": "catchup", "status": "failed"}),
                "last_completed_at": latest_catchup.get("completed_at"),
                "last_program_title": latest_catchup.get("program_title"),
                "last_speed_mbps": catchup_stats.get("speed_mbps"),
                "last_realtime_x": catchup_stats.get("realtime_x"),
            }
        ),
        "latest_summary_at": serialize(
            (database.summaries.find_one(sort=[("created_at", -1)]) or {}).get("created_at")
        ),
        "normalizer_pool": _normalizer_pool(),
        "media_lifecycle": serialize(media_lifecycle_status(database)),
    }


class MaintenanceUpdate(BaseModel):
    services: list[str]
    draining: bool


@app.get("/api/system/maintenance")
def get_maintenance() -> dict:
    from iptv_pilot.common.runtime import maintenance_status

    return maintenance_status(database)


@app.post("/api/system/maintenance")
def set_maintenance(payload: MaintenanceUpdate) -> dict:
    from iptv_pilot.common.runtime import maintenance_status

    allowed = {"recorder", "encoder", "asr", "llm", "push", "web", "background",
               "scheduler", "epg-engine", "stream-quality", "channel-sync"}
    if not payload.services or not set(payload.services) <= allowed:
        raise HTTPException(status_code=422, detail="不支持的维护服务")
    for name in payload.services:
        database.settings.update_one({"key": f"drain:{name}"},
                                     {"$set": {"value": payload.draining}}, upsert=True)
    return maintenance_status(database)


def _normalizer_pool() -> dict:
    """Describe the live-normalizer pool: manually pinned channels and their health."""
    rows = []
    for channel_id in sorted(normalized_channel_ids()):
        channel = database.channels.find_one(
            {"channel_id": channel_id},
            {"name": 1, "name_override": 1, "normalizer_quality": 1},
        )
        quality = (channel or {}).get("normalizer_quality") or {}
        rows.append(
            {
                "channel_id": channel_id,
                "name": (channel or {}).get("name_override")
                or (channel or {}).get("name")
                or channel_id,
                "manual": True,
                "healthy": quality.get("healthy"),
                "measured_at": quality.get("measured_at"),
                "segment_timing": quality.get("segment_timing"),
            }
        )
    return {"channels": rows, "max_concurrency": int(live_normalize_settings()["max_channels"])}


@app.post("/api/bookmarks", status_code=201)
def create_bookmark(payload: BookmarkCreate) -> dict:
    document = payload.model_dump()
    document["item_id"] = object_id(document["item_id"])
    document["created_at"] = datetime.now(UTC)
    result = database.bookmarks.update_one(
        {"user": document["user"], "item_type": document["item_type"], "item_id": document["item_id"]},
        {"$set": document},
        upsert=True,
    )
    bookmark = database.bookmarks.find_one(
        {"_id": result.upserted_id}
        if result.upserted_id
        else {"user": document["user"], "item_type": document["item_type"], "item_id": document["item_id"]}
    )
    return serialize(bookmark)


@app.get("/api/bookmarks")
def bookmarks(user: str = "default") -> list[dict]:
    return serialize(list(database.bookmarks.find({"user": user}).sort("created_at", -1)))


@app.delete("/api/bookmarks/{bookmark_id}", status_code=204, response_class=Response)
def delete_bookmark(bookmark_id: str) -> Response:
    result = database.bookmarks.delete_one({"_id": object_id(bookmark_id)})
    if not result.deleted_count:
        raise HTTPException(status_code=404, detail="收藏不存在")
    return Response(status_code=204)


def main() -> None:
    uvicorn.run(
        "iptv_pilot.web.main:app",
        host=os.getenv("WEB_HOST", "0.0.0.0"),
        port=int(os.getenv("WEB_PORT", "8080")),
    )


if __name__ == "__main__":
    main()
