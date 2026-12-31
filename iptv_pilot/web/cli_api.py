"""Isolated, explicitly enabled API for scoped CLI clients."""

import hmac
import json
import math
import os
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from bson import ObjectId
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import Field, StringConstraints, ValidationError
from pymongo.errors import DuplicateKeyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from iptv_pilot import __version__
from iptv_pilot.llm.traceable import identify
from iptv_pilot.scheduler.planning import find_duplicate_subscription
from iptv_pilot.web import cli_contracts as contracts
from iptv_pilot.web.cli_contracts import StrictBody

PREFIX = "/api/cli/v1"
api = FastAPI(openapi_url=None, redirect_slashes=False)
COMMANDS = {
    "read": ["epg search", "recordings list"],
    "content": ["summaries show", "transcripts show"],
    "subscribe": ["subscriptions preview", "subscriptions apply"],
}
Scope = Literal["read", "content", "subscribe"]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=100000)]


class Pair(StrictBody):
    scopes: list[Scope] = Field(min_length=1, max_length=3)
    name: Label


class Preview(StrictBody):
    keyword: Label
    push_enabled: bool = False
    llm_enabled: bool = False
    asr_enabled: bool = True
    live_asr_enabled: bool = True
    asr_model: Literal["tiny", "base", "small", "medium"] = "small"


class Apply(StrictBody):
    plan_id: str = Field(pattern=r"^[a-f0-9]{24}$")


def db():
    from iptv_pilot.web import main

    return main.database


def ok(**data):
    return {"ok": True, "data": data}


def error(status, code):
    return JSONResponse(
        {
            "ok": False,
            "error": {"code": code, "message": code.replace("_", " "), "retryable": status >= 500},
        },
        status_code=status,
        headers={"Cache-Control": "no-store"},
    )


@api.exception_handler(StarletteHTTPException)
async def http_error(request, exc):
    code = (
        exc.detail
        if isinstance(exc, HTTPException)
        else {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "invalid_request")
    )
    return error(exc.status_code, code)


@api.exception_handler(RequestValidationError)
async def invalid(request, exc):
    return error(422, "invalid_request")


@api.middleware("http")
async def gate(request: Request, call_next):
    admin = os.getenv("WEB_API_TOKEN", "")
    if os.getenv("CLI_API_ENABLED") != "1" or not admin.strip():
        return error(404, "not_found")
    headers = request.headers.getlist("authorization")
    if len(headers) != 1 or not headers[0].startswith("Bearer "):
        return error(401, "invalid_token")
    bearer = headers[0][7:]
    request.state.admin = secrets.compare_digest(bearer.encode(), admin.encode())
    request.state.digest = hmac.digest(admin.encode(), bearer.encode(), "sha256").hex()
    try:
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response
    except Exception:
        # Driver and validation errors may contain credentials, paths or raw documents.
        return error(503, "service_unavailable")


def administrator(request: Request):
    if not request.state.admin:
        raise HTTPException(403, "admin_required")


def client(request: Request):
    if request.state.admin:
        raise HTTPException(403, "client_required")
    token = db().cli_tokens.find_one({"digest": request.state.digest})
    if not token:
        raise HTTPException(401, "invalid_token")
    return token


def check_scope(token, scope):
    if scope not in token["scopes"]:
        raise HTTPException(403, "insufficient_scope")


def require(scope):
    def check(token=Depends(client)):
        check_scope(token, scope)
        return token

    return Depends(check)


def oid(value):
    if not ObjectId.is_valid(value):
        raise HTTPException(404, "not_found")
    return ObjectId(value)


# Reject the whole field if it looks like a locator or credential. Never stringify objects.
PRIVATE = re.compile(
    r"[/\\]|(?:https?|rtsp|udp|file|data):|(?:bearer|password|secret|token|api[_-]?key|authorization)\b\s*[:= ]|cli_[\w-]{20,}|\b(?:\d{1,3}\.){3}\d{1,3}\b|[\x00-\x08\x0b-\x1f]",
    re.I,
)


def clean(value):
    if not isinstance(value, str):
        return None
    if PRIVATE.search(value) or os.environ["WEB_API_TOKEN"] in value:
        return "[redacted]"
    return value


def identifier(value):
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, str) and re.fullmatch(r"[\w.-]{1,100}", value) and clean(value) == value:
        return value
    return None


def stamp(value):
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=UTC)).isoformat()
    return None


@api.post("/tokens", dependencies=[Depends(administrator)])
def pair(body: Pair):
    if clean(body.name) != body.name:
        raise HTTPException(422, "invalid_name")
    raw = "cli_" + secrets.token_urlsafe(32)
    digest = hmac.digest(os.environ["WEB_API_TOKEN"].encode(), raw.encode(), "sha256").hex()
    tokens = db().cli_tokens
    tokens.create_index("digest", unique=True)
    identity = ObjectId()
    tokens.insert_one(
        {"_id": identity, "digest": digest, "name": body.name, "scopes": sorted(set(body.scopes))}
    )
    return ok(id=str(identity), token=raw)


@api.delete("/tokens/{identity}", dependencies=[Depends(administrator)])
def revoke(identity: str):
    if not db().cli_tokens.delete_one({"_id": oid(identity)}).deleted_count:
        raise HTTPException(404, "not_found")
    return ok(id=identity, revoked=True)


@api.get("/capabilities")
def capabilities(token=Depends(client)):
    scopes = token["scopes"]
    return ok(
        version=__version__,
        timezone=ZoneInfo(os.getenv("TZ", "Asia/Shanghai")).key,
        scopes=scopes,
        commands=[cmd for scope in scopes for cmd in COMMANDS[scope]],
    )


def page(rows, limit, offset):
    return ok(items=rows[:limit], next_offset=offset + limit if len(rows) > limit else None)


def program(row):
    return dict(
        id=identifier(row["_id"]),
        title=clean(row.get("title")),
        channel_id=identifier(row.get("channel_id")),
        start_time=stamp(row.get("start_time")),
        end_time=stamp(row.get("end_time")),
    )


def matching(keyword, window=None):
    pattern = re.compile(re.escape(keyword), re.I)
    query = {"$or": [{"title": pattern}, {"description": pattern}]}
    if window:
        query["start_time"] = window
    return (
        db()
        .epg_programs.find(query, {"title": 1, "channel_id": 1, "start_time": 1, "end_time": 1})
        .sort([("start_time", 1), ("_id", 1)])
    )


@api.get("/epg/search", dependencies=[require("read")])
def search(
    q: Annotated[str, Query(min_length=1, max_length=100)], limit: Limit = 20, offset: Offset = 0
):
    if not q.strip() or clean(q) != q:
        raise HTTPException(422, "invalid_query")
    rows = matching(q.strip()).skip(offset).limit(limit + 1)
    return page([program(row) for row in rows], limit, offset)


CURRENT = {"ready_for_push": {"$ne": False}, "outdated": {"$ne": True}}


@api.get("/recordings", dependencies=[require("read")])
def recordings(
    limit: Limit = 20,
    offset: Offset = 0,
    status: Annotated[str, Query(pattern=r"^[a-z_]{1,40}$")] | None = None,
):
    query = {"status": status} if status else {}
    rows = list(
        db()
        .recordings.find(query)
        .sort([("start_time", -1), ("_id", -1)])
        .skip(offset)
        .limit(limit + 1)
    )
    summaries = (
        db()
        .summaries.find(
            {**CURRENT, "recording_id": {"$in": [row["_id"] for row in rows]}}, {"recording_id": 1}
        )
        .sort("_id", 1)
    )
    ids = {s["recording_id"]: identifier(s["_id"]) for s in summaries}
    return page(
        [
            {
                **program(row),
                "program_title": clean(row.get("program_title")),
                "status": identifier(row.get("status")),
                "summary_id": ids.get(row["_id"]),
                "media_state": identifier(row.get("media_state")),
                "partial": row.get("partial") if isinstance(row.get("partial"), bool) else None,
            }
            for row in rows
        ],
        limit,
        offset,
    )


def position(row):
    result = {"part_id": identifier(row.get("part_id", "main"))}
    for key in ("start", "end", "media_start", "media_end", "point_index"):
        n = row.get(key)
        if type(n) in (float, int) and math.isfinite(n):
            result[key] = n
    return result


@api.get("/summaries/{identity}", dependencies=[require("content")])
def summary(identity: str):
    row = db().summaries.find_one({"_id": oid(identity), **CURRENT})
    if not row:
        raise HTTPException(404, "summary_not_found")
    return ok(
        id=identity,
        recording_id=identifier(row.get("recording_id")),
        program_title=clean(row.get("program_title")),
        created_at=stamp(row.get("created_at")),
        summary_text=clean(row.get("summary_text")),
        key_points=[clean(p) for p in row.get("key_points", []) if isinstance(p, str)],
        evidence=[
            {
                **position(e),
                "segment_id": identifier(e.get("segment_id")),
                "quote": clean(e.get("quote")),
            }
            for e in row.get("evidence", [])
        ],
    )


@api.get("/recordings/{identity}/transcript", dependencies=[require("content")])
def transcript(identity: str, limit: Limit = 20, offset: Offset = 0):
    rid = oid(identity)
    if not db().recordings.find_one({"_id": rid}, {"_id": 1}):
        raise HTTPException(404, "recording_not_found")
    row = db().transcripts.find_one(
        {"recording_id": rid}, {"segments": {"$slice": [offset, limit + 1]}, "_id": 1}
    )
    if not row:
        raise HTTPException(404, "transcript_not_found")
    segments = identify(row.get("segments", []))
    return page(
        [
            {
                **position(s),
                "id": identifier(s["id"]),
                "text": clean(s.get("text")),
                "recording_id": identity,
            }
            for s in segments
        ],
        limit,
        offset,
    )


def now():
    return datetime.now(UTC)


def signature(plan, token):
    # Bind the immutable preview to this database installation and the issuing credential.
    instance = db().cli_identity.find_one({"_id": "instance"})
    if not instance:
        raise HTTPException(409, "invalid_plan")
    payload = json.dumps(
        [instance["nonce"], str(plan["_id"]), str(plan["owner"]), plan["preview"]], sort_keys=True
    )
    return hmac.digest(token["digest"].encode(), payload.encode(), "sha256").hex()


@api.post("/subscriptions/preview")
def preview(body: Preview, token=require("subscribe")):
    from iptv_pilot.web.main import SubscriptionCreate

    if clean(body.keyword) != body.keyword:
        raise HTTPException(422, "invalid_keyword")
    params = SubscriptionCreate(
        name=body.keyword, match_type="keyword", **body.model_dump()
    ).model_dump()
    start = now()
    end = start + timedelta(days=7)
    expires = start + timedelta(minutes=10)
    rows = [program(row) for row in matching(body.keyword, {"$gte": start, "$lt": end}).limit(11)]
    pid = ObjectId()
    data = dict(
        plan_id=str(pid),
        expires_at=stamp(expires),
        parameters=params,
        effects={
            "continuous": True,
            "all_channels": True,
            "record_future_matches": True,
            "asr_enabled": body.asr_enabled,
            "live_asr_enabled": body.live_asr_enabled,
            "may_incur_model_cost": body.llm_enabled,
            "push_enabled": body.push_enabled,
        },
        preview_from=stamp(start),
        preview_until=stamp(end),
        matches=rows[:10],
        truncated=len(rows) > 10,
    )
    db().cli_identity.update_one(
        {"_id": "instance"}, {"$setOnInsert": {"nonce": secrets.token_hex(32)}}, upsert=True
    )
    plans = db().cli_plans
    plans.create_index("expires_at", expireAfterSeconds=86400)
    plan = {"_id": pid, "owner": token["_id"], "preview": data, "expires_at": expires}
    plan["signature"] = signature(plan, token)
    plans.insert_one(plan)
    return ok(**data)


def load_plan(identity, token=None):
    query = {"_id": oid(identity)}
    if token:
        query["owner"] = token["_id"]
    plan = db().cli_plans.find_one(query)
    if not plan:
        raise HTTPException(404, "plan_not_found")
    if token is None:
        token = db().cli_tokens.find_one({"_id": plan["owner"]})
    if (
        not token
        or "subscribe" not in token["scopes"]
        or not secrets.compare_digest(signature(plan, token), plan["signature"])
    ):
        raise HTTPException(409, "invalid_plan")
    if datetime.fromisoformat(plan["preview"]["expires_at"]) <= now():
        raise HTTPException(410, "plan_expired")
    return plan, token


@api.get("/plans/{identity}", dependencies=[Depends(administrator)])
def inspect_plan(identity: str):
    plan, token = load_plan(identity)
    return ok(
        **plan["preview"],
        token_id=str(token["_id"]),
        name=clean(token["name"]),
        approved=bool(plan.get("approved")),
    )


@api.post("/plans/{identity}/approve", dependencies=[Depends(administrator)])
def approve(identity: str, body: StrictBody):
    plan, _ = load_plan(identity)
    result = db().cli_plans.update_one(
        {"_id": plan["_id"], "signature": plan["signature"], "expires_at": {"$gt": now()}},
        {"$set": {"approved": True}},
    )
    if not result.matched_count:
        raise HTTPException(409, "invalid_plan")
    return ok(plan_id=identity, approved=True)


@api.post("/subscriptions/apply")
def apply(body: Apply, token=require("subscribe")):
    plan, _ = load_plan(body.plan_id, token)
    if not plan.get("approved"):
        raise HTTPException(409, "approval_required")
    pid = plan["_id"]
    result = ok(subscription_id=str(pid))
    if plan.get("applied"):
        return result
    params = plan["preview"]["parameters"]
    subscriptions = db().subscriptions
    duplicate = find_duplicate_subscription(
        params, list(subscriptions.find({"enabled": True, "_id": {"$ne": pid}})), now()
    )
    # The unique Mongo _id is the commit point, including after an ambiguous write timeout.
    # Keep the receipt separately so replay after a Web deletion cannot recreate the rule.
    if not subscriptions.find_one({"_id": pid}):
        if duplicate:
            raise HTTPException(409, "duplicate_subscription")
        plan, _ = load_plan(body.plan_id)
        if plan.get("applied"):
            return result
        try:
            subscriptions.insert_one({"_id": pid, **params, "created_at": now()})
        except DuplicateKeyError:
            if not subscriptions.find_one({"_id": pid}):
                raise
    db().cli_plans.update_one({"_id": pid}, {"$set": {"applied": True}})
    return result


def list_channels(body, token):
    from iptv_pilot.web.main import channel_display

    rows = (
        db()
        .channels.find(
            {"enabled": True, "disabled": {"$ne": True}, "m3u_url": {"$exists": True}},
            {"_id": 0, "channel_id": 1, "name": 1, "name_override": 1},
        )
        .sort([("channel_id", 1), ("_id", 1)])
        .skip(body.offset)
        .limit(body.limit + 1)
    )
    return page(
        [
            {
                "channel_id": identifier(row.get("channel_id")),
                "name": clean(channel_display(row)["name"]),
            }
            for row in rows
        ],
        body.limit,
        body.offset,
    )


@dataclass(frozen=True)
class Capability:
    description: str
    scope: Scope
    risk: Literal["read", "write"]
    inputs: type[StrictBody]
    output: type[StrictBody]
    handler: Callable


# Only explicit adapters can be called. FastAPI route dependencies do not run on direct calls.
REGISTRY = {
    "channels.list": Capability(
        "List enabled channels.",
        "read",
        "read",
        contracts.Pagination,
        contracts.Page[contracts.Channel],
        list_channels,
    ),
    "epg.search": Capability(
        "Search program titles and descriptions.",
        "read",
        "read",
        contracts.Search,
        contracts.Page[contracts.Program],
        lambda b, _: search(**b.model_dump()),
    ),
    "recordings.list": Capability(
        "List recordings by status.",
        "read",
        "read",
        contracts.Recordings,
        contracts.Page[contracts.Recording],
        lambda b, _: recordings(**b.model_dump()),
    ),
    "summaries.show": Capability(
        "Read a current summary by summary ID.",
        "content",
        "read",
        contracts.Identity,
        contracts.Summary,
        lambda b, _: summary(b.id),
    ),
    "transcripts.show": Capability(
        "Read transcript segments by recording ID.",
        "content",
        "read",
        contracts.Transcript,
        contracts.Page[contracts.Segment],
        lambda b, _: transcript(b.id, b.limit, b.offset),
    ),
    "subscriptions.preview": Capability(
        "Create a temporary keyword plan for review.",
        "subscribe",
        "write",
        Preview,
        contracts.Plan,
        preview,
    ),
    "subscriptions.apply": Capability(
        "Apply an independently approved plan.",
        "subscribe",
        "write",
        Apply,
        contracts.Receipt,
        apply,
    ),
}


@api.get("/manifest")
def manifest(token=Depends(client)):
    return ok(
        protocol_version=1,
        capabilities=[
            dict(
                id=key,
                description=entry.description,
                scope=entry.scope,
                risk=entry.risk,
                inputSchema=entry.inputs.model_json_schema(),
                outputSchema=entry.output.model_json_schema(),
            )
            for key, entry in REGISTRY.items()
            if entry.scope in token["scopes"]
        ],
    )


@api.post("/call")
def call(body: contracts.Call, token=Depends(client)):
    entry = REGISTRY.get(body.id)
    if entry is None:
        raise HTTPException(404, "not_found")
    check_scope(token, entry.scope)
    try:
        args = entry.inputs.model_validate(body.input)
    except ValidationError:
        raise HTTPException(422, "invalid_request") from None
    result = entry.handler(args, token)
    entry.output.model_validate(result["data"])
    return result
