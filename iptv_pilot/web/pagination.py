"""Stable bounded database pages; cursors are tied to their filter and sort."""

import base64
import hashlib
import json
import re
from datetime import UTC, datetime, timedelta

from bson import ObjectId, json_util
from fastapi import HTTPException

SPECS = {
    "recordings": ("recordings", "start_time", ["program_title", "channel_id"]),
    "summaries": ("summaries", "created_at", ["program_title", "summary_text", "channel_id"]),
    "subscriptions": ("subscriptions", "_id", ["name", "keyword", "channel_id"]),
    "channels": ("channels", "_id", ["name", "name_override", "channel_id", "category", "category_override"]),
    "sources": ("sources", "_id", ["label", "channel_id", "url", "note"]),
    "bookmarks": ("bookmarks", "_id", ["note"]),
    "push-events": ("push_events", "_id", ["provider", "status", "error"]),
}


def page(database, kind, *, limit=50, cursor=None, q="", channel=None, status=None, group=None, first=None, last=None, order="desc"):
    if kind not in SPECS:
        raise HTTPException(404, "未知列表")
    collection, field, search = SPECS[kind]
    query = {}
    if q.strip():
        pattern = {"$regex": re.escape(q.strip()), "$options": "i"}
        query["$or"] = [{key: pattern} for key in search]
        if kind == "sources":
            query["$or"] += [{"saved_channel."+key: pattern} for key in ("name", "name_override")]
    if channel:
        query["channel_id"] = None if channel == "__unbound__" and kind == "sources" else channel
    if group and kind == "sources":
        from iptv_pilot.sources.models import source_group_query

        group_filter = source_group_query(group)
        if "$or" in query and "$or" in group_filter:
            query = {"$and": [query, group_filter]}
        else:
            query.update(group_filter)
    if status:
        if kind in {"subscriptions", "sources", "channels"}:
            if status not in {"enabled", "disabled"}:
                raise HTTPException(422, "无效订阅状态")
            if kind == "channels":
                query["disabled"] = True if status == "disabled" else {"$ne": True}
            else:
                query["enabled"] = status == "enabled"
        else:
            query["status"] = status
    if first or last:
        timefield = "start_time" if kind == "recordings" else "created_at" if kind != "push-events" else "updated_at"
        query[timefield] = {**({"$gte": first} if first else {}), **({"$lt": last} if last else {})}
    if kind == "summaries":
        query.update(ready_for_push={"$ne": False}, outdated={"$ne": True})
    if kind == "bookmarks":
        query["user"] = "default"
        if q.strip():
            pattern = {"$regex": re.escape(q.strip()), "$options": "i"}
            query["$or"] += [{"item_type": typ, f"saved_{typ}.{key}": pattern} for typ in ("recording", "summary")
                              for key in ("program_title", "channel_id")]
    scope = hashlib.sha256(json.dumps([kind, query, order], default=str, sort_keys=True).encode()).hexdigest()[:24]
    direction = -1 if order == "desc" else 1
    if cursor:
        try:
            if len(cursor) > 2048:
                raise ValueError()
            data = json_util.loads(base64.urlsafe_b64decode(cursor+"="*(-len(cursor)%4)))
            if data["scope"] != scope or not isinstance(data["id"], ObjectId):
                raise ValueError()
            value = data["value"]
            if field != "_id" and value is not None and not isinstance(value, datetime):
                raise ValueError()
            op = "$lt" if direction == -1 else "$gt"
            if field == "_id":
                after = {"_id": {op: data["id"]}}
            else:
                cases = [{field: value, "_id": {op: data["id"]}}]
                if value is not None:
                    cases.append({field: {op: value}})
                    if direction == -1:
                        cases.append({field: None})
                elif direction == 1:
                    cases.append({field: {"$ne": None}})
                after = {"$or": cases}
            query = {"$and": [query, after]}
        except Exception as exc:
            raise HTTPException(400, "分页标记无效或筛选条件已变化，请从第一页开始") from exc
    projection = {"embedding": 0, "segments": 0, "stream_candidates": 0, "stream_quality": 0,
                  "raw_m3u": 0, "live_preview": 0, "recording_parts": 0}
    if kind == "channels":
        projection.pop("raw_m3u")  # Derive display category before stripping raw data.
    sort = [(field, direction)] + ([("_id", direction)] if field != "_id" else [])
    if kind in {"bookmarks", "sources"} and q.strip():
        pipeline = []
        if kind == "bookmarks":
            pipeline.append({"$match": {"user": "default"}})
            for typ, coll in (("recording", "recordings"), ("summary", "summaries")):
                pipeline.append({"$lookup": {"from": coll, "localField": "item_id", "foreignField": "_id",
                    "pipeline": [{"$project": {"program_title": 1, "channel_id": 1}}], "as": "saved_"+typ}})
        else:
            pipeline.append({"$lookup": {"from": "channels", "localField": "channel_id", "foreignField": "channel_id",
                "pipeline": [{"$project": {"name": 1, "name_override": 1}}], "as": "saved_channel"}})
        rows = list(database[collection].aggregate(pipeline+[
            {"$match": query}, {"$sort": dict(sort)}, {"$limit": limit+1},
            {"$project": {"saved_recording": 0, "saved_summary": 0, "saved_channel": 0}}]))
    else:
        rows = list(database[collection].find(query, projection).sort(sort).limit(limit+1))
    more, rows = len(rows) > limit, rows[:limit]
    following = None
    if more and rows:
        row = rows[-1]
        following = base64.urlsafe_b64encode(json_util.dumps({"scope": scope, "value": row.get(field), "id": row["_id"]}).encode()).decode().rstrip("=")
    return {"items": rows, "next_cursor": following, "has_more": more}


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _epg_cutoffs(database, channel: str | None) -> tuple[bool, dict[int, list[str]], dict[str, int]]:
    from iptv_pilot.settings import load_catchup

    global_enabled = bool(load_catchup(database).get("enabled", True))
    cutoffs: dict[int, list[str]] = {}
    channel_cutoff: dict[str, int] = {}
    if not global_enabled:
        return False, cutoffs, channel_cutoff
    ch_query = {"channel_id": channel} if channel else {"catchup.enabled": True}
    for ch in database.channels.find(ch_query, {"channel_id": 1, "catchup": 1}):
        cu = ch.get("catchup")
        cid = ch.get("channel_id")
        if not cid or not isinstance(cu, dict) or not cu.get("enabled"):
            continue
        if cu.get("health") == "auth_expired":
            continue
        eff_days = min(7, max(1, int(cu.get("days") or 7)))
        cutoffs.setdefault(eff_days, []).append(cid)
        channel_cutoff[cid] = eff_days
    return True, cutoffs, channel_cutoff


def _epg_partition_filter(
    kind: str,
    anchor: datetime,
    channel: str | None,
    cutoffs: dict[int, list[str]],
    channel_cutoff: dict[str, int],
) -> dict | None:
    if kind == "live":
        return {"start_time": {"$lte": anchor}, "end_time": {"$gt": anchor}}
    if kind == "upcoming":
        return {"start_time": {"$gt": anchor, "$lt": anchor + timedelta(days=2)}}
    if kind == "catchup":
        if not cutoffs:
            return None
        if channel:
            if channel not in channel_cutoff:
                return None
            return {
                "start_time": {"$gte": anchor - timedelta(days=channel_cutoff[channel]), "$lte": anchor},
                "end_time": {"$lte": anchor},
            }
        window_or = [
            {"channel_id": {"$in": cids}, "start_time": {"$gte": anchor - timedelta(days=eff_days), "$lte": anchor}}
            for eff_days, cids in sorted(cutoffs.items())
        ]
        return {"$and": [{"end_time": {"$lte": anchor}}, {"$or": window_or}]}
    # kind == "history": ended programmes outside catchup eligibility
    if not cutoffs:
        return {"start_time": {"$lte": anchor}, "end_time": {"$lte": anchor}}
    if channel:
        if channel in channel_cutoff:
            return {
                "start_time": {"$lt": anchor - timedelta(days=channel_cutoff[channel])},
                "end_time": {"$lte": anchor},
            }
        return {"start_time": {"$lte": anchor}, "end_time": {"$lte": anchor}}
    eligible_all = sorted(channel_cutoff.keys())
    outside_parts: list[dict] = [{"channel_id": {"$nin": eligible_all}, "start_time": {"$lte": anchor}}]
    outside_parts.extend(
        {"channel_id": {"$in": cids}, "start_time": {"$lt": anchor - timedelta(days=eff_days)}}
        for eff_days, cids in sorted(cutoffs.items())
    )
    return {"$and": [{"end_time": {"$lte": anchor}}, {"$or": outside_parts}]}


def search_epg(
    database,
    *,
    q: str,
    channel: str | None = None,
    limit: int = 50,
    window: str | None = None,
    cursor: str | None = None,
    paged: bool = False,
    now: datetime | None = None,
) -> dict:
    """Bounded keyset-paginated EPG search prioritising live, recent catchup, and near future."""
    trimmed = q.strip()
    if not trimmed:
        raise HTTPException(422, "请输入搜索关键词")
    if cursor and not paged:
        raise HTTPException(400, "分页游标仅支持分页查询模式")
    effective_window = window or ("recent" if paged else "all")
    if effective_window == "recent":
        parts = [("live", -1), ("catchup", -1), ("upcoming", 1)]
    elif effective_window == "history":
        parts = [("history", -1)]
    elif effective_window == "all":
        parts = [("live", -1), ("catchup", -1), ("upcoming", 1), ("history", -1)]
    else:
        raise HTTPException(422, "无效搜索窗口")

    scope = hashlib.sha256(
        json.dumps({"q": trimmed, "channel": channel or "", "window": effective_window}, sort_keys=True).encode()
    ).hexdigest()[:24]

    if cursor:
        try:
            if len(cursor) > 2048:
                raise ValueError()
            data = json_util.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
            if (
                not isinstance(data, dict)
                or data.get("scope") != scope
                or not isinstance(data.get("anchor"), datetime)
                or not isinstance(data.get("part"), int)
                or data["part"] < 0
                or data["part"] >= len(parts)
                or not isinstance(data.get("start_time"), datetime)
                or not isinstance(data.get("id"), ObjectId)
            ):
                raise ValueError()
            anchor = _ensure_utc(data["anchor"])
            start_part = data["part"]
            after_start = _ensure_utc(data["start_time"])
            after_id = data["id"]
        except Exception as exc:
            raise HTTPException(400, "分页标记无效或筛选条件已变化，请从第一页开始") from exc
    else:
        moment = _ensure_utc(now) if now is not None else datetime.now(UTC)
        anchor = moment.replace(microsecond=(moment.microsecond // 1000) * 1000)
        start_part = 0
        after_start = None
        after_id = None

    _, cutoffs, channel_cutoff = _epg_cutoffs(database, channel)
    pattern = {"$regex": re.escape(trimmed), "$options": "i"}
    base_clauses: list[dict] = [{"$or": [{"title": pattern}, {"description": pattern}]}]
    if channel:
        base_clauses.append({"channel_id": channel})

    collected: list[tuple[int, dict]] = []
    for part_idx in range(start_part, len(parts)):
        if len(collected) >= limit + 1:
            break
        part_name, direction = parts[part_idx]
        part_filter = _epg_partition_filter(part_name, anchor, channel, cutoffs, channel_cutoff)
        if part_filter is None:
            continue
        clauses = list(base_clauses)
        clauses.append(part_filter)
        if part_idx == start_part and after_start is not None and after_id is not None:
            op = "$lt" if direction == -1 else "$gt"
            clauses.append(
                {"$or": [{"start_time": {op: after_start}}, {"start_time": after_start, "_id": {op: after_id}}]}
            )
        need = (limit + 1) - len(collected)
        rows = list(
            database.epg_programs.find({"$and": clauses})
            .sort([("start_time", direction), ("_id", direction)])
            .limit(need)
        )
        for row in rows:
            collected.append((part_idx, row))

    has_more = len(collected) > limit
    page_pairs = collected[:limit]
    next_cursor = None
    if has_more and page_pairs:
        last_part, last_row = page_pairs[-1]
        next_cursor = base64.urlsafe_b64encode(
            json_util.dumps(
                {
                    "scope": scope,
                    "anchor": anchor,
                    "part": last_part,
                    "start_time": last_row["start_time"],
                    "id": last_row["_id"],
                }
            ).encode()
        ).decode().rstrip("=")
    return {
        "items": [row for _, row in page_pairs],
        "next_cursor": next_cursor,
        "has_more": has_more,
        "window": effective_window,
        "anchor": anchor,
    }


def setup(database):
    database.recordings.create_index([("start_time", -1), ("_id", -1)])
    database.recordings.create_index([("status", 1), ("start_time", -1), ("_id", -1)])
    database.recordings.create_index([("channel_id", 1), ("start_time", -1), ("_id", -1)])
    database.summaries.create_index([("created_at", -1), ("_id", -1)])
    database.epg_programs.create_index([("start_time", -1), ("_id", -1)])
    database.epg_programs.create_index([("channel_id", 1), ("start_time", -1), ("_id", -1)])
    database.epg_programs.create_index([("end_time", 1), ("start_time", -1), ("_id", -1)])
