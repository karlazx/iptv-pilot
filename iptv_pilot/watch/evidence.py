"""Create and retire watch clips and screenshots on their dedicated volume."""

import hashlib
import math
import shutil
import subprocess
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from pymongo import ReturnDocument

from iptv_pilot.common import media_refs
from iptv_pilot.common.ffmpeg import ffmpeg_environment
from iptv_pilot.watch import prepare_lock
from iptv_pilot.watch.recordings import media_reference
from iptv_pilot.watch.settings import (
    GIB,
    RECORDING_RESERVE,
    load,
    media_path,
    media_root,
)

LEASE = timedelta(minutes=6)
WAIT_SECONDS = 30
CLIP_BYTES_PER_SECOND = 420_000
SHOT_BYTES = 512 * 1024


def setup(database):
    prepare_lock(database, "evidence")
    database.watch_events.create_index([("evidence.state", 1), ("evidence.next_at", 1)])
    database.watch_events.create_index([("evidence.state", 1), ("evidence.expires_at", 1)])
    database.watch_events.create_index("evidence_scope")
    database.media_readers.create_index("watch_expires_at", expireAfterSeconds=0)


def covered_media(database, event, root):
    hit = event["first_at"]
    wanted_start = hit - timedelta(seconds=event["pre_seconds"])
    wanted_end = max(hit + timedelta(seconds=1), hit + timedelta(seconds=event["post_seconds"]))
    rows = list(database.watch_segments.find({
        "epoch": event["epoch"], "end_at": {"$gt": wanted_start}, "start_at": {"$lt": wanted_end},
    }).sort("seq", 1))
    center = next((i for i, row in enumerate(rows) if row["start_at"] <= hit < row["end_at"]), None)
    if center is None:
        return None
    left = right = center
    while left and adjacent(rows[left - 1], rows[left]):
        left -= 1
    while right + 1 < len(rows) and adjacent(rows[right], rows[right + 1]):
        right += 1
    selected = rows[left:right + 1]
    start, end = max(wanted_start, selected[0]["start_at"]), min(wanted_end, selected[-1]["end_at"])
    if end <= hit or not all(media_path(root, row["relative_path"]).is_file() for row in selected):
        return None
    return {
        "inputs": [media_path(root, row["relative_path"]) for row in selected],
        "seek": (start - selected[0]["start_at"]).total_seconds(), "start_at": start, "end_at": end,
        "partial": start > wanted_start + timedelta(milliseconds=250)
                   or end < wanted_end - timedelta(milliseconds=250),
    }


def adjacent(first, second):
    return (first["seq"] + 1 == second["seq"]
            and abs((first["end_at"] - second["start_at"]).total_seconds()) < 0.5)


def claim(database, now):
    return database.watch_events.find_one_and_update({
        "evidence.state": {"$in": ["pending", "saving"]}, "evidence.next_at": {"$lte": now},
        "$or": [{"evidence.until": None}, {"evidence.until": {"$lte": now}}],
    }, {"$set": {"evidence.state": "saving", "evidence.token": uuid4().hex,
                  "evidence.until": now + LEASE}},
        sort=[("evidence.next_at", 1), ("created_at", 1)], return_document=ReturnDocument.AFTER)


def owner(event):
    return {"_id": event["_id"], "evidence.state": "saving", "evidence.token": event["evidence"]["token"]}


def reserve(database, event, storage, clip_bytes, disk_free):
    def transaction(session):
        database.watch_runtime.update_one({"_id": "evidence"}, {"$inc": {"version": 1}}, session=session)
        totals = next(iter(database.watch_events.aggregate([
            {"$match": {"_id": {"$ne": event["_id"]}, "evidence.state": {"$in": ["saving", "available"]}}},
            {"$group": {"_id": None, "saved": {"$sum": "$evidence.bytes"},
                        "reserved": {"$sum": "$evidence.reserved"}}},
        ], session=session)), {})
        reserved = totals.get("reserved", 0)
        available = min(storage.evidence_gib * GIB - totals.get("saved", 0),
                        disk_free - RECORDING_RESERVE) - reserved
        if clip_bytes > available:
            return None
        scope = list(database.watch_events.find({
            "_id": {"$ne": event["_id"]}, "evidence_scope": event["evidence_scope"],
            "evidence.state": {"$in": ["saving", "available"]},
        }, {"evidence.screenshots": 1, "evidence.slots": 1}, session=session))
        occupied = sum(len(row["evidence"].get("screenshots", [])) + row["evidence"].get("slots", 0) for row in scope)
        scope_remaining = max(0, 20 - occupied)
        slots = max(0, min(event.get("screenshots", 2), scope_remaining, (available - clip_bytes) // SHOT_BYTES))
        result = database.watch_events.update_one(owner(event), {"$set": {
            "evidence.reserved": clip_bytes + slots * SHOT_BYTES, "evidence.slots": slots,
        }}, session=session)
        return slots if result.matched_count else None

    with database.client.start_session() as session:
        return session.with_transaction(transaction)


def update(database, event, info, now):
    fields = {"evidence": info}
    if event["source"] == "independent" and info["state"] == "unavailable":
        fields.update(review_state="unavailable", reviewed_at=now, review_reason=info["reason"])
    return database.watch_events.update_one(owner(event), {"$set": fields}).matched_count


def ffmpeg(binary, args, timeout):
    subprocess.run([binary, "-hide_banner", "-nostdin", "-v", "error", "-y", *args],
                   check=True, timeout=timeout, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, env=ffmpeg_environment(binary))


def asset(root, path):
    return {"relative_path": path.relative_to(root).as_posix(), "bytes": path.stat().st_size}


def render(database, event, root, binary, assembly, recording_path, offset, slots):
    directory = root / "evidence" / str(event["_id"])
    directory.mkdir(parents=True, exist_ok=True)
    token = event["evidence"]["token"]
    clip = None
    path = recording_path
    screenshots = []
    created = []
    try:
        with ExitStack() as readers:
            if assembly:
                manifest = directory / f"{token}.concat"
                temporary = directory / f"{token}.tmp.mp4"
                path = directory / f"{token}.mp4"
                created.extend([manifest, temporary, path])
                for source in assembly["inputs"]:
                    readers.enter_context(media_refs.MediaReader(database, source))
                # Only paths built from an internally generated epoch and segment name enter this manifest.
                manifest.write_text("".join("file '" + str(source).replace("'", "'\\''") + "'\n"
                                            for source in assembly["inputs"]), encoding="utf-8")
                duration = (assembly["end_at"] - assembly["start_at"]).total_seconds()
                ffmpeg(binary, [
                    "-f", "concat", "-safe", "0", "-i", str(manifest), "-ss", str(assembly["seek"]),
                    "-t", str(duration), "-map", "0:v:0?", "-map", "0:a:0?", "-c:v", "libx264",
                    "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-threads", "1",
                    "-maxrate", "2800k", "-bufsize", "5600k", "-c:a", "aac", "-b:a", "112k",
                    "-movflags", "+faststart", "-fs", str(math.ceil(duration * CLIP_BYTES_PER_SECOND) + GIB // 256),
                    str(temporary),
                ], min(210, max(45, duration * 2)))
                temporary.replace(path)
                clip = asset(root, path)
                offset = (event["first_at"] - assembly["start_at"]).total_seconds()
            elif slots:
                readers.enter_context(media_refs.MediaReader(database, path))

            hashes = set()
            for index in range(slots):
                point = offset + index * 2
                if assembly:
                    point = min(point, max(0, duration - 0.3))
                temporary = directory / f"{token}-{index}.tmp.jpg"
                final = directory / f"{token}-{index}.jpg"
                created.extend([temporary, final])
                try:
                    ffmpeg(binary, ["-ss", str(point), "-i", str(path), "-frames:v", "1",
                                    "-vf", "scale=min(960\\,iw):-2", "-threads", "1",
                                    "-q:v", "5", str(temporary)], 20)
                except (subprocess.SubprocessError, OSError):
                    continue
                if not temporary.is_file() or temporary.stat().st_size > SHOT_BYTES:
                    continue
                digest = hashlib.sha256(temporary.read_bytes()).hexdigest()
                if digest in hashes:
                    continue
                hashes.add(digest)
                temporary.replace(final)
                screenshots.append({**asset(root, final), "id": f"shot-{index}", "offset": point})
        kept = {item["relative_path"] for item in screenshots}
        if clip:
            kept.add(clip["relative_path"])
        for item in created:
            if item.relative_to(root).as_posix() not in kept:
                item.unlink(missing_ok=True)
        return clip, screenshots
    except Exception:
        for item in created:
            item.unlink(missing_ok=True)
        raise


def reap(database, root, now):
    for event in database.watch_events.find({
        "evidence.state": "available", "evidence.expires_at": {"$lte": now},
    }).limit(15):
        evidence = event["evidence"]
        files = [media_path(root, item["relative_path"]) for item in
                 ([evidence["clip"]] if evidence.get("clip") else []) + evidence.get("screenshots", [])]
        if media_refs.retire_files(database, files, root):
            database.watch_events.update_one({"_id": event["_id"], "evidence.state": "available"},
                {"$set": {"evidence": {"state": "expired", "expires_at": evidence["expires_at"]}}})
            database.media_readers.update_many({"_id": {"$in": [media_refs.key(path) for path in files]},
                                                "retired": True}, {"$set": {
                "watch_expires_at": datetime.now(UTC) + timedelta(days=1),
            }})
            for parent in {file.parent for file in files}:
                if parent.is_dir() and not any(parent.iterdir()):
                    parent.rmdir()


def reap_orphans(database, root, now):
    folder = root / "evidence"
    if not folder.is_dir():
        return
    claimed = database.watch_runtime.update_one({
        "_id": "evidence", "$or": [{"orphan_scan_at": None},
                                  {"orphan_scan_at": {"$lte": now - timedelta(minutes=5)}}],
    }, {"$set": {"orphan_scan_at": now}})
    if not claimed.matched_count:
        return
    threshold = (now - LEASE * 2).timestamp()
    for path in folder.glob("*/*"):
        if (not path.is_file() or path.is_symlink() or path.parent.is_symlink()
                or path.stat().st_mtime >= threshold):
            continue
        if not database.watch_events.find_one({"$or": [
            {"evidence.clip.relative_path": path.relative_to(root).as_posix()},
            {"evidence.screenshots.relative_path": path.relative_to(root).as_posix()},
        ]}, {"_id": 1}):
            path.unlink(missing_ok=True)
            if path.parent.is_dir() and not any(path.parent.iterdir()):
                path.parent.rmdir()


def run_once(database, binary, *, root=None, now=None):
    root = root or media_root()
    now = now or datetime.now(UTC)
    reap(database, root, now)
    reap_orphans(database, root, now)
    event = claim(database, now)
    if event is None:
        return
    assembly = recording_path = None
    offset = 0
    if event["source"] == "independent":
        assembly = covered_media(database, event, root)
        due = event["first_at"] + timedelta(seconds=event["post_seconds"] + WAIT_SECONDS)
        if (assembly is None or assembly["end_at"] < event["first_at"] + timedelta(seconds=event["post_seconds"])) and now < due:
            update(database, event, {"state": "pending", "next_at": now + timedelta(seconds=3)}, now)
            return
    else:
        row = database.recordings.find_one({"_id": event["recording_id"]})
        media = media_reference(row, event)
        if media["state"] == "saving" and now - event["created_at"] < timedelta(days=1):
            update(database, event, {"state": "pending", "next_at": now + timedelta(seconds=30)}, now)
            return
        if media["state"] == "available":
            part = next((part for part in row.get("recording_parts", []) if part["id"] == media.get("part_id")), None)
            recording_path = Path(part["path"] if part else row["file_path"])
            offset = media["offset"]
    if assembly is None and (recording_path is None or not recording_path.is_file()):
        update(database, event, {"state": "unavailable", "reason": "media_unavailable"}, now)
        return
    storage = load(database)
    root.mkdir(parents=True, exist_ok=True)
    clip_bytes = (math.ceil((assembly["end_at"] - assembly["start_at"]).total_seconds() * CLIP_BYTES_PER_SECOND)
                  + GIB // 256) if assembly else 0
    slots = reserve(database, event, storage, clip_bytes, shutil.disk_usage(root).free)
    if slots is None or not (assembly or slots):
        reason = "evidence_capacity" if slots is None else "screenshot_budget"
        update(database, event, {"state": "unavailable", "reason": reason}, now)
        return
    try:
        clip, screenshots = render(database, event, root, binary, assembly, recording_path, offset, slots)
        sizes = (clip["bytes"] if clip else 0) + sum(shot["bytes"] for shot in screenshots)
        if sizes > clip_bytes + slots * SHOT_BYTES or not (clip or screenshots):
            raise ValueError("evidence size exceeded its reservation or no frame was available")
        evidence = {"state": "available", "clip": clip, "screenshots": screenshots, "bytes": sizes,
                    "expires_at": now + timedelta(days=storage.retention_days)}
        if assembly:
            evidence.update({key: assembly[key] for key in ("start_at", "end_at", "partial")})
    except Exception:
        update(database, event, {"state": "unavailable", "reason": "render_failed"}, now)
    else:
        # If MongoDB loses the response, recovery checks the published manifest before deleting any files.
        if update(database, event, evidence, now):
            return
    # Failed or replaced attempts can never appear at a URL.
    directory = root / "evidence" / str(event["_id"])
    for path in directory.glob(f"{event['evidence']['token']}*"):
        path.unlink(missing_ok=True)
