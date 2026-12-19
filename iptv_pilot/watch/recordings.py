"""Ingest watch events from the current epoch of existing recordings."""

from datetime import UTC, datetime, timedelta

from bson import ObjectId

from iptv_pilot.scheduler.rules import occurrences
from iptv_pilot.watch import enrichment_deadline, prepare_lock
from iptv_pilot.watch.matching import evidence_time, hits, recorded_matches
from iptv_pilot.watch.rules import active_at, normalize

MAX_LIVE_AGE = timedelta(minutes=5)
SAME_MENTION = timedelta(seconds=1)
REVIEW_LIFETIME = timedelta(days=2)


def setup(database):
    prepare_lock(database, "events")
    database.live_chunks.create_index([("lane", 1), ("state", 1), ("done_at", 1), ("_id", 1)])
    database.watch_ingested.create_index("expires_at", expireAfterSeconds=0)
    database.watch_events.create_index([("channel_id", 1), ("term_key", 1), ("first_at", -1)])
    database.watch_events.create_index([("first_at", -1), ("_id", -1)])
    database.watch_events.create_index([("review_state", 1), ("review_after", 1)])
    database.watch_event_points.create_index([("channel_id", 1), ("term_key", 1), ("at", 1)])
    database.watch_event_points.create_index([("event_id", 1), ("at", -1)])


def store_hit(database, recording, chunk, rule, match, now, session):
    collection = database.watch_events
    instant = evidence_time(recording["capture_started_at"], match)
    cutoff = instant - timedelta(minutes=rule["cooldown_minutes"])
    rule_key = str(rule["_id"])
    identity = {"channel_id": recording["channel_id"], "term_key": match["term_key"]}
    compatible = {**identity, "term_key": {"$in": [match["term_key"], f"text:{normalize(match['term'])}"]}}
    rule_first = f"rule_first.{rule_key}"
    # Prefer the event shared by rules matching the same evidence time.
    nearby = database.watch_event_points.find_one({
        **compatible, "at": {"$gte": instant - SAME_MENTION, "$lte": instant + SAME_MENTION},
    }, sort=[("at", 1), ("_id", 1)], session=session)
    event = collection.find_one({"_id": nearby["event_id"]}, session=session) if nearby else None
    if event is None:
        event = collection.find_one({
            **compatible, "rule_ids": rule["_id"], "first_at": {"$gte": cutoff - timedelta(days=1)},
            rule_first: {"$gt": cutoff, "$lte": instant},
        }, sort=[("first_at", -1), ("_id", -1)], session=session)
    if event is None:
        event_id = ObjectId()
        independent = recording["_id"] is None
        window = next((item["start_time"] for item in occurrences(rule, instant, instant)
                       if item["start_time"] <= instant < item["end_time"]), instant)
        scope = f"{recording['channel_id']}:{window.isoformat()}" if independent else str(recording["_id"])
        program = database.epg_programs.find_one(
            {"channel_id": recording["channel_id"],
             "start_time": {"$lte": instant}, "end_time": {"$gt": instant}},
            {"title": 1, "start_time": 1, "end_time": 1}, session=session,
        )
        epg_program = {"title": program["title"], "start_time": program["start_time"],
                       "end_time": program["end_time"]} if program else None
        ready_delay = min(max(rule.get("post_seconds", 60), 45), 90)
        ready_at = instant + timedelta(seconds=ready_delay)
        deadline_at = enrichment_deadline(instant, ready_at)
        collection.insert_one({
            "_id": event_id, **identity, "term": match["term"], "text": match["text"],
            "first_at": instant, "created_at": now, "review_after": now,
            "recording_id": recording["_id"], "epoch": chunk["epoch"],
            "offset": match["offset"], "end_offset": match["end_offset"],
            "verification_forms": match["verification_forms"],
            "rule_ids": [rule["_id"]], "rule_first": {rule_key: instant},
            "review_state": "pending", "notification_state": "pending",
            "source": "independent" if independent else "recording",
            "language": chunk.get("language") if independent else None,
            "evidence_scope": scope, "evidence": {"state": "pending", "next_at": now},
            "pre_seconds": rule["pre_seconds"], "post_seconds": rule["post_seconds"],
            "screenshots": rule.get("screenshots", 2),
            "epg_program": epg_program,
            "enrichment": {
                "state": "pending",
                "ready_at": ready_at,
                "deadline_at": deadline_at,
            },
        }, session=session)
    else:
        event_id = event["_id"]
        update = {"$addToSet": {"rule_ids": rule["_id"]}}
        if rule_key not in event["rule_first"]:
            update["$set"] = {rule_first: instant}
        if event.get("evidence", {}).get("state") == "pending" and abs(event["first_at"] - instant) <= SAME_MENTION:
            update["$max"] = {"pre_seconds": rule["pre_seconds"], "post_seconds": rule["post_seconds"],
                              "screenshots": rule.get("screenshots", 2)}
        collection.update_one({"_id": event_id}, update, session=session)
    point_id = f"{event_id}:{chunk['_id']}:{match['offset']}"
    database.watch_event_points.update_one({"_id": point_id}, {"$setOnInsert": {
        "event_id": event_id, **identity, "at": instant, "recording_id": recording["_id"],
        "epoch": chunk["epoch"], "offset": match["offset"],
    }}, upsert=True, session=session)
    return event_id


def consume(database, chunk, now, after_hits, *, independent=False):
    def transaction(session):
        # Taking the write lock before reading prevents two workers from creating
        # separate events for the same mention under snapshot isolation.
        database.watch_runtime.update_one({"_id": "events"}, {"$inc": {"version": 1}}, session=session)
        if database.watch_ingested.find_one({"_id": chunk["_id"]}, session=session):
            return
        if independent:
            recording = {"_id": None, "channel_id": chunk["channel_id"],
                         "capture_started_at": chunk["start_at"] - timedelta(seconds=chunk["media_start"])}
            sources = database.watch_segments
            previous_filter = {"epoch": chunk["epoch"]}
        else:
            recording = database.recordings.find_one({
                "_id": chunk["recording_id"], "live_epoch": chunk["epoch"],
            }, session=session)
            sources = database.live_chunks
            previous_filter = {"recording_id": chunk["recording_id"], "epoch": chunk["epoch"], "lane": "draft"}
        if recording and recording.get("claim_id", chunk["epoch"]) == chunk["epoch"] and recording.get("capture_started_at"):
            rules = list(database.watch_rules.find(
                {"enabled": True, "channel_id": recording["channel_id"]}, session=session).sort("_id", 1))
            term_ids = {ObjectId(key) for rule in rules for key in rule["term_ids"]}
            terms = {str(row["_id"]): row for row in database.watch_terms.find(
                {"_id": {"$in": list(term_ids)}}, session=session)}
            previous = sources.find_one({**previous_filter, "seq": chunk["seq"] - 1},
                {"state": 1, "asr_state": 1, "segments": 1}, session=session) if rules and chunk["seq"] else None
            if (previous and previous.get("state", previous.get("asr_state")) in {"ready", "processing"}
                    and now - chunk["done_at"] < timedelta(seconds=15)):
                return
            event_ids = set()
            for rule in rules:
                for match in hits(rule, terms, (previous or {}).get("segments", []), chunk["segments"]):
                    instant = evidence_time(recording["capture_started_at"], match)
                    if instant >= max(rule["match_since"], now - MAX_LIVE_AGE) and active_at(rule, instant):
                        event_ids.add(store_hit(database, recording, chunk, rule, match, now, session))
            after_hits(database, event_ids, now, session)
        database.watch_ingested.insert_one({
            "_id": chunk["_id"], "expires_at": now + timedelta(days=1),
        }, session=session)

    with database.client.start_session() as session:
        session.with_transaction(transaction)


def recent_chunks(database, now, *, independent=False):
    collection = database.watch_segments if independent else database.live_chunks
    fields = {"asr_state": "done"} if independent else {"lane": "draft", "state": "done"}
    return collection.aggregate([
        {"$match": {**fields, "done_at": {"$gte": now - MAX_LIVE_AGE}}},
        {"$sort": {"done_at": 1, "_id": 1}},
        {"$lookup": {"from": "watch_ingested", "localField": "_id", "foreignField": "_id", "as": "receipt"}},
        {"$match": {"receipt.0": {"$exists": False}}},
        {"$limit": 30},
        {"$project": {"path": 0, "receipt": 0}},
    ])


def media_reference(recording, event):
    if not recording:
        return {"state": "unavailable"}
    if recording.get("media_state") == "purged":
        return {"state": "unavailable"}
    offset = event["offset"]
    parts = recording.get("recording_parts", [])
    if parts:
        capture = recording.get("timeline_origin") or recording.get("capture_started_at")
        if capture is None:
            return {"state": "unavailable"}
        timeline_offset = (event["first_at"] - capture).total_seconds()
        for part in parts:
            if (part.get("sealed") and part.get("epoch") == event["epoch"]
                    and part["offset"] <= timeline_offset < part["offset"] + part["duration"]):
                return {"state": "available", "part_id": part["id"],
                        "offset": timeline_offset - part["offset"]}
        if recording["status"] == "recording" and recording.get("live_epoch") == event["epoch"]:
            return {"state": "saving"}
        return {"state": "unavailable"}
    if recording.get("claim_id", recording.get("live_epoch")) != event["epoch"]:
        return {"state": "unavailable"}
    if recording["status"] == "recording" and not recording.get("file_path"):
        return {"state": "saving"}
    if recording.get("file_path") and recording["status"] != "failed":
        return {"state": "available", "offset": offset}
    return {"state": "unavailable"}


def review_events(database, now):
    for event in database.watch_events.find({
        "source": {"$ne": "independent"}, "review_state": "pending", "review_after": {"$lte": now},
    }).sort("review_after", 1).limit(30):
        row = database.recordings.find_one({"_id": event["recording_id"]})
        media = media_reference(row, event)
        transcript = None
        if row and row.get("asr_state") == "done" and row.get("transcript_id"):
            transcript = database.transcripts.find_one({"_id": row["transcript_id"]}, {"segments": 1})
        condition = {"_id": event["_id"], "review_state": "pending"}
        if transcript and media["state"] == "available":
            relevant = [s for s in transcript["segments"] if s.get("part_id", "main") == media.get("part_id", "main")]
            local = [{"start": s.get("media_start", s["start"]), "end": s.get("media_end", s["end"]),
                      "text": s["text"], "word": s.get("word", False)} for s in relevant]
            verified = recorded_matches({**event, "offset": media["offset"],
                                         "end_offset": media["offset"] + event["end_offset"] - event["offset"]}, local)
            update = {"review_state": "confirmed" if verified else "unconfirmed", "reviewed_at": now}
        elif not row or now - event["created_at"] >= REVIEW_LIFETIME:
            update = {"review_state": "unavailable", "reviewed_at": now,
                      "review_reason": "formal_transcript_unavailable"}
        else:
            update = {"review_after": now + timedelta(seconds=30)}
        database.watch_events.update_one(condition, {"$set": update})


def run_once(database, after_hits):
    now = datetime.now(UTC)
    for chunk in recent_chunks(database, now):
        consume(database, chunk, now, after_hits)
    for chunk in recent_chunks(database, now, independent=True):
        consume(database, chunk, now, after_hits, independent=True)
    review_events(database, now)
