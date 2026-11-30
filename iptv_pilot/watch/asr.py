"""Bounded, low-priority transcription for sealed watch media and evidence reviews."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from pymongo import ReturnDocument

from iptv_pilot.asr.audio import audio_windows
from iptv_pilot.asr.inference import get_session
from iptv_pilot.common.media_refs import MediaReader
from iptv_pilot.common.runtime import is_draining
from iptv_pilot.settings import load_asr
from iptv_pilot.watch.matching import recorded_matches
from iptv_pilot.watch.settings import media_path, media_root

MAX_QUEUE = 24
LIVE_AGE = timedelta(minutes=5)
LEASE = timedelta(minutes=3)


def infer(path, language, *, review=False, prompt=None, database=None):
    asr = load_asr(database)
    backend = asr["backend"]
    model = None if backend == "mock" else get_session(asr["model"], database)
    result = []
    for offset, audio in audio_windows(str(path), seconds=30):
        local = (model.transcribe(audio, words=not review, language=language, prompt=prompt) if model else [
            {"start": 0, "end": min(1, len(audio) / 16000), "text": "ASR mock watch transcript"},
        ])
        result.extend({**row, "start": row["start"] + offset, "end": row["end"] + offset} for row in local)
    runtime = model.metadata() if model else {"engine": "mock", "device": "cpu"}
    return result, {**runtime, "language": language}


def eligible(now):
    return {"$or": [{"asr_state": "ready"}, {"asr_state": "processing", "asr_until": {"$lte": now}}]}


def run_segment(database, now, root, transcribe):
    rows = database.watch_segments
    rows.update_many({"$and": [eligible(now), {"$or": [
        {"end_at": {"$lt": now - LIVE_AGE}}, {"asr_attempts": {"$gte": 2}},
    ]}]}, {"$set": {"asr_state": "gap", "asr_reason": "asr_expired_or_exhausted"}})
    token = uuid4().hex
    job = rows.find_one_and_update({
        **eligible(now), "end_at": {"$gte": now - LIVE_AGE}, "asr_attempts": {"$lt": 2},
    }, {"$set": {"asr_state": "processing", "asr_token": token, "asr_until": now + LEASE},
        "$inc": {"asr_attempts": 1}},
        sort=[("start_at", 1)], return_document=ReturnDocument.AFTER)
    if job is None:
        return False
    owner = {"_id": job["_id"], "asr_token": token, "asr_state": "processing"}
    try:
        path = media_path(root, job["relative_path"])
        with MediaReader(database, path):
            text, runtime = transcribe(path, job["language"])
        offset = job["media_start"]
        segments = [{**row, "start": row["start"] + offset, "end": row["end"] + offset}
                    for row in text if 0 <= row["start"] < row["end"] and row["start"] + offset < job["media_end"]]
        update = {"asr_state": "done", "segments": segments, "done_at": datetime.now(UTC),
                  "runtime": runtime}
    except Exception as error:
        update = {"asr_state": "ready" if job["asr_attempts"] < 2 else "gap",
                  "asr_reason": type(error).__name__}
    rows.update_one(owner, {"$set": update, "$unset": {"asr_token": "", "asr_until": ""}})
    return True


def review(database, now, root, transcribe):
    events = database.watch_events
    token = uuid4().hex
    event = events.find_one_and_update({
        "source": "independent", "review_state": "pending", "evidence.state": "available",
        "evidence.expires_at": {"$gt": now},
        "$or": [{"review_until": None}, {"review_until": {"$lte": now}}],
    }, {"$set": {"review_token": token, "review_until": now + LEASE}},
        sort=[("created_at", 1)], return_document=ReturnDocument.AFTER)
    if event is None:
        return False
    try:
        asset = event["evidence"]["clip"]
        path = media_path(root, asset["relative_path"])
        with MediaReader(database, path):
            segments, runtime = transcribe(path, event["language"], review=True)
        point = (event["first_at"] - event["evidence"]["start_at"]).total_seconds()
        matched = recorded_matches({**event, "offset": point, "end_offset": point + max(
            0, event["end_offset"] - event["offset"])}, segments)
        update = {"review_state": "confirmed" if matched else "unconfirmed", "review_runtime": runtime}
    except Exception as error:
        update = {"review_state": "unavailable", "review_reason": type(error).__name__}
    events.update_one({"_id": event["_id"], "review_token": token}, {
        "$set": {**update, "reviewed_at": datetime.now(UTC)},
        "$unset": {"review_token": "", "review_until": ""},
    })
    return True


def run_once(database, *, root=None, transcribe=None):
    if is_draining(database, "asr"):
        return False
    now = datetime.now(UTC)
    root = root or media_root()
    if transcribe is None:
        def transcribe(path, language, *, review=False, prompt=None):
            return infer(path, language, review=review, prompt=prompt, database=database)
    return run_segment(database, now, root, transcribe) or review(database, now, root, transcribe)
