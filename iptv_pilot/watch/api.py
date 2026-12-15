"""Watch endpoints protected by the application's existing API middleware."""

import re
from datetime import UTC, datetime, timedelta

from bson import ObjectId
from fastapi import APIRouter, BackgroundTasks, HTTPException, Query
from fastapi.responses import FileResponse

from iptv_pilot.common.media_refs import MediaBusy, MediaReader
from iptv_pilot.watch import enabled, prepare_lock
from iptv_pilot.watch.recordings import media_reference
from iptv_pilot.watch.rules import Rule, Term, conflict
from iptv_pilot.watch.settings import Storage, load, media_path, media_root, save
from iptv_pilot.web.live import LiveProxyError, LiveTokenSigner


def router(get_database, serialize, object_id, *, recording_playback=None):
    routes = APIRouter(prefix="/api/watch")
    assets = APIRouter(prefix="/watch/assets")
    signer = LiveTokenSigner(lifetime_seconds=300)

    def database():
        if not enabled():
            raise HTTPException(404, "实时关注未启用")
        return get_database()

    @routes.get("/status")
    def status():
        if not enabled():
            return {"enabled": False}
        now = datetime.now(UTC)
        db = database()
        capture = db.watch_runtime.find_one(
            {"_id": "capture", "lease_until": {"$gt": now}},
            {"_id": 0, "state": 1, "channel_id": 1, "channels": 1, "updated_at": 1},
        )
        capture = capture or {"state": "offline", "channels": []}
        storage_cfg = load(db)
        runtime = None
        if capture["state"] == "reuse_recording":
            row = db.recordings.find_one({"channel_id": capture["channel_id"], "status": "recording"},
                                         {"asr_runtime": 1}) or {}
            runtime = row.get("asr_runtime")
        elif capture.get("channel_id"):
            item = db.watch_segments.find_one({"channel_id": capture["channel_id"], "asr_state": "done"},
                {"runtime": 1}, sort=[("end_at", -1)]) or {}
            runtime = item.get("runtime")
        oldest = db.watch_segments.find_one({"asr_state": {"$in": ["ready", "processing"]}},
                                           {"end_at": 1}, sort=[("end_at", 1)])
        cache = next(iter(db.watch_segments.aggregate([
            {"$group": {"_id": None, "bytes": {"$sum": "$size_bytes"}}},
        ])), {})
        usage = next(iter(db.watch_events.aggregate([
            {"$match": {"evidence.state": {"$in": ["saving", "available"]}}},
            {"$group": {"_id": None, "bytes": {"$sum": {"$ifNull": ["$evidence.bytes", "$evidence.reserved"]}}}},
        ])), {})
        spans = list(db.watch_coverage.find({"state": {"$nin": ["independent", "reuse_recording"]}},
                     {"_id": 0, "channel_id": 1, "state": 1, "start_at": 1, "through": 1})
                     .sort("through", -1).limit(12))
        for row in db.watch_segments.find({"asr_state": "gap"},
                {"channel_id": 1, "start_at": 1, "end_at": 1, "asr_reason": 1}).sort("end_at", -1).limit(12):
            spans.append({"channel_id": row["channel_id"], "start_at": row["start_at"], "through": row["end_at"],
                          "state": "asr_queue_full" if row.get("asr_reason") == "asr_queue_full" else "asr_gap"})
        gaps = sorted(spans, key=lambda item: item["through"], reverse=True)[:12]
        return serialize({"enabled": True, "capture": capture, "runtime": runtime, "coverage_gaps": gaps,
                          "max_concurrent_channels": storage_cfg.max_concurrent_channels,
                          "cache_bytes": cache.get("bytes", 0), "evidence_bytes": usage.get("bytes", 0),
                          "queue_lag_seconds": max(0, int((now - oldest["end_at"]).total_seconds())) if oldest else 0})

    @routes.get("/settings/storage")
    def storage():
        return load(database()).model_dump()

    @routes.put("/settings/storage")
    def store(payload: Storage):
        save(database(), payload)
        return payload.model_dump()

    @routes.get("/rules")
    def rules():
        db = database()
        items = list(db.watch_rules.find().sort("_id", 1))
        now = datetime.now(UTC)
        since = now - timedelta(hours=24)

        hit_stats: dict[str, dict] = {}
        for row in db.watch_events.find(
            {"first_at": {"$gte": since}},
            {"rule_id": 1, "first_at": 1},
        ):
            rid = str(row.get("rule_id") or "")
            if not rid:
                continue
            bucket = hit_stats.setdefault(rid, {"count": 0, "last_hit_at": None})
            bucket["count"] += 1
            first_at = row.get("first_at")
            if first_at and (bucket["last_hit_at"] is None or first_at > bucket["last_hit_at"]):
                bucket["last_hit_at"] = first_at

        cov_stats: dict[str, dict[str, float]] = {}
        for span in db.watch_coverage.find(
            {"through": {"$gte": since}},
            {"channel_id": 1, "state": 1, "start_at": 1, "through": 1},
        ):
            ch = span.get("channel_id")
            if not ch or not span.get("start_at") or not span.get("through"):
                continue
            start_at = max(span["start_at"], since)
            dur = max(0.0, (span["through"] - start_at).total_seconds())
            bucket = cov_stats.setdefault(ch, {"covered": 0.0, "gap": 0.0})
            if span.get("state") in {"independent", "reuse_recording"}:
                bucket["covered"] += dur
            elif span.get("state") not in {"idle", None}:
                bucket["gap"] += dur

        live_by_channel: dict[str, str] = {}
        capture = db.watch_runtime.find_one(
            {"_id": "capture", "lease_until": {"$gt": now}},
            {"_id": 0, "state": 1, "channel_id": 1, "channels": 1},
        )
        if capture:
            for entry in capture.get("channels") or []:
                if entry.get("channel_id"):
                    live_by_channel[entry["channel_id"]] = entry.get("state") or ""
            if not live_by_channel and capture.get("channel_id"):
                live_by_channel[capture["channel_id"]] = capture.get("state") or ""

        for item in items:
            rid = str(item["_id"])
            ch = item.get("channel_id") or ""
            hits = hit_stats.get(rid) or {"count": 0, "last_hit_at": None}
            cov = cov_stats.get(ch) or {"covered": 0.0, "gap": 0.0}
            item["stats"] = {
                "recent_hits_24h": hits["count"],
                "last_hit_at": hits["last_hit_at"],
                "coverage_seconds_24h": round(cov["covered"]),
                "gap_seconds_24h": round(cov["gap"]),
                "live_state": live_by_channel.get(ch) if item.get("enabled") else None,
            }
        return serialize(items)

    def save_rule(payload, rule_id=None):
        db = database()
        rule = payload.model_dump()
        now = datetime.now(UTC)
        ids = list({ObjectId(key) for key in rule["term_ids"]})
        if not rule["keywords"] and not ids:
            raise HTTPException(422, "请填写命中词或选择词条")

        def save(session):
            # Serialize the application's conflict check across concurrent requests.
            db.watch_runtime.update_one({"_id": "rules"}, {"$inc": {"version": 1}}, session=session)
            current = db.watch_rules.find_one({"_id": rule_id}, session=session)
            if current is None and not creating:
                raise HTTPException(404, "关注规则不存在")
            if not db.channels.find_one({"channel_id": rule["channel_id"]}, session=session):
                raise HTTPException(422, "频道不存在")
            terms = list(db.watch_terms.find({"_id": {"$in": ids}}, session=session))
            if len(ids) != len(terms) or any(term.get("channel_id") not in (None, rule["channel_id"]) for term in terms):
                raise HTTPException(422, "词条不存在或不适用于此频道")
            others = db.watch_rules.find({"enabled": True, "_id": {"$ne": rule_id}}, session=session)
            max_concurrent = load(db).max_concurrent_channels
            overlap = conflict(rule, others, now, max_concurrent=max_concurrent)
            if overlap:
                same_channel = overlap["channel_id"] == rule["channel_id"]
                detail = (
                    "同频道的重叠规则需要使用相同转写语言"
                    if same_channel
                    else f"同时段并发监测频道数超过上限（当前 {max_concurrent} 路）"
                )
                raise HTTPException(409, f"{detail}（{overlap['name']}）")
            match_fields = ("channel_id", "time_rule", "keywords", "term_ids", "exclude", "enabled", "language")
            changed = current is None or any(current.get(key) != rule[key] for key in match_fields)
            document = {"_id": rule_id, **rule, "updated_at": now,
                        "match_since": now if changed else current["match_since"]}
            db.watch_rules.replace_one({"_id": rule_id}, document, upsert=creating, session=session)
            return serialize(document)

        creating = rule_id is None
        rule_id = ObjectId() if creating else object_id(rule_id)
        prepare_lock(db, "rules")
        with db.client.start_session() as session:
            return session.with_transaction(save)

    @routes.post("/rules", status_code=201)
    def create_rule(payload: Rule):
        return save_rule(payload)

    @routes.put("/rules/{rule_id}")
    def update_rule(rule_id: str, payload: Rule):
        return save_rule(payload, rule_id)

    @routes.get("/terms")
    def terms():
        return serialize(list(database().watch_terms.find().sort("name", 1)))

    def save_term(payload, term_id=None):
        db = database()
        document = payload.model_dump()
        channel_id = document["channel_id"]
        if channel_id and not db.channels.find_one({"channel_id": channel_id}):
            raise HTTPException(422, "频道不存在")
        if term_id is None:
            document["_id"] = db.watch_terms.insert_one(document).inserted_id
        else:
            document["_id"] = object_id(term_id)
            current = db.watch_terms.find_one({"_id": document["_id"]})
            if current is None:
                raise HTTPException(404, "词条不存在")
            if current.get("channel_id") != channel_id:
                raise HTTPException(409, "要更改适用频道，请新建词条")
            db.watch_terms.replace_one({"_id": document["_id"]}, document)
        return serialize(document)

    @routes.post("/terms", status_code=201)
    def create_term(payload: Term):
        return save_term(payload)

    @routes.put("/terms/{term_id}")
    def update_term(term_id: str, payload: Term):
        return save_term(payload, term_id)

    @routes.get("/events")
    def events(before: str | None = None, limit: int = Query(30, ge=1, le=100),
               q: str = Query("", max_length=200), channel_id: str | None = Query(None, max_length=100),
               review_state: str | None = Query(None, max_length=40)):
        collection = database().watch_events
        clauses: list[dict] = []
        if before:
            marker = collection.find_one({"_id": object_id(before)}, {"first_at": 1})
            if marker is None:
                raise HTTPException(404, "分页游标不存在")
            clauses.append({"$or": [{"first_at": {"$lt": marker["first_at"]}},
                                    {"first_at": marker["first_at"], "_id": {"$lt": marker["_id"]}}]})
        keyword = q.strip()
        if keyword:
            # re.escape keeps user input literal (no ReDoS) while matching Chinese substrings.
            pattern = {"$regex": re.escape(keyword), "$options": "i"}
            clauses.append({"$or": [{"term": pattern}, {"text": pattern},
                                    {"context_text": pattern}, {"epg_program.title": pattern}]})
        if channel_id:
            clauses.append({"channel_id": channel_id})
        if review_state:
            clauses.append({"review_state": review_state})
        filter_ = {"$and": clauses} if clauses else {}
        items = list(collection.find(filter_, {"rule_first": 0, "verification_forms": 0, "evidence": 0,
                                               "review_token": 0})
                     .sort([("first_at", -1), ("_id", -1)]).limit(limit + 1))
        return serialize({"items": items[:limit], "next": items[limit - 1]["_id"] if len(items) > limit else None})

    @routes.get("/events/{event_id}")
    def event_detail(event_id: str):
        db = database()
        event = db.watch_events.find_one({"_id": object_id(event_id)}, {"rule_first": 0, "verification_forms": 0})
        if event is None:
            raise HTTPException(404, "关注命中不存在")
        evidence = event.pop("evidence", {})
        now = datetime.now(UTC)
        status = evidence.get("state")
        if status == "available" and evidence["expires_at"] <= now:
            status = "expired"
        public = {"state": status, "reason": evidence.get("reason"), "screenshots": []}
        if status == "available":
            public["screenshots"] = [{"id": row["id"], "offset": row["offset"],
                                      "url": link(event_id, row["id"])} for row in evidence.get("screenshots", [])]
            public.update({key: evidence[key] for key in ("start_at", "end_at", "partial", "expires_at")
                           if key in evidence})
        if event.get("source") == "independent":
            media = {"state": "saving" if status in {"pending", "saving"} else (status or "unavailable")}
            if status == "available" and evidence.get("clip"):
                media.update(url=link(event_id, "clip"),
                             offset=(event["first_at"] - evidence["start_at"]).total_seconds())
        else:
            media = media_reference(db.recordings.find_one({"_id": event["recording_id"]}), event)
            if media["state"] == "available" and recording_playback:
                media["url"] = link(event_id, "recording")
        points = list(db.watch_event_points.find({"event_id": event["_id"]}, {"at": 1, "offset": 1})
                      .sort("at", -1).limit(30))
        event.pop("review_token", None)
        return serialize({**event, "media": media, "evidence": public, "points": points})

    @routes.post("/events/{event_id}/escalate-catchup")
    def escalate_catchup(event_id: str):
        """Idempotently schedule the full-program catchup recording for one hit."""
        from iptv_pilot.watch.escalation import escalate_event

        db = database()
        event = db.watch_events.find_one({"_id": object_id(event_id)})
        if event is None:
            raise HTTPException(404, "关注命中不存在")
        return serialize(escalate_event(db, event))

    def link(event_id, asset_id):
        return f"/watch/assets/{event_id}/{asset_id}?token={signer.sign(f'{event_id}/{asset_id}')}"

    @assets.get("/{event_id}/{asset_id}")
    def play_asset(event_id: str, asset_id: str, background: BackgroundTasks, token: str = ""):
        db = database()
        try:
            if signer.verify_payload(token) != f"{event_id}/{asset_id}":
                raise LiveProxyError("wrong watch asset")
        except LiveProxyError as exc:
            raise HTTPException(403, "回看链接无效或已过期") from exc
        if asset_id == "recording" and recording_playback:
            event = db.watch_events.find_one({"_id": object_id(event_id), "recording_id": {"$ne": None}})
            recording = db.recordings.find_one({"_id": event["recording_id"]}) if event else None
            if not recording or media_reference(recording, event)["state"] != "available":
                raise HTTPException(404, "关注录像不可用")
            return recording_playback(recording, event, background)
        event = db.watch_events.find_one({"_id": object_id(event_id)}, {"evidence": 1})
        evidence = (event or {}).get("evidence", {})
        if evidence.get("state") == "expired" or (evidence.get("state") == "available"
                                                  and evidence["expires_at"] <= datetime.now(UTC)):
            raise HTTPException(410, "关注证据已过期")
        if evidence.get("state") != "available":
            raise HTTPException(404, "关注证据不存在")
        asset = evidence.get("clip") if asset_id == "clip" else next(
            (item for item in evidence.get("screenshots", []) if item["id"] == asset_id), None)
        if asset is None:
            raise HTTPException(404, "关注证据不存在")
        try:
            target = media_path(media_root(), asset["relative_path"])
            if not target.is_file():
                raise FileNotFoundError(target)
            reader = MediaReader(db, target)
            reader.__enter__()
        except (ValueError, FileNotFoundError, MediaBusy) as exc:
            raise HTTPException(404, "关注证据不可用") from exc
        background.add_task(reader.close)
        return FileResponse(target, media_type="video/mp4" if asset_id == "clip" else "image/jpeg",
                            headers={"Cache-Control": "private, no-store"}, background=background)

    endpoints = APIRouter()
    endpoints.include_router(routes)
    endpoints.include_router(assets)
    return endpoints
