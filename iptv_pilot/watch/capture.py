"""Own one independent capture and yield its connection to scheduled recordings."""

import csv
import logging
import math
import os
import shutil
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from pymongo import timeout

from iptv_pilot.common import media_refs
from iptv_pilot.common.ffmpeg import ffmpeg_environment
from iptv_pilot.common.runtime import is_draining
from iptv_pilot.settings import load_live_analysis
from iptv_pilot.sources.resolver import candidates
from iptv_pilot.watch import prepare_lock
from iptv_pilot.watch.asr import MAX_QUEUE
from iptv_pilot.watch.rules import active_at
from iptv_pilot.watch.settings import (
    GIB,
    RECORDING_RESERVE,
    load,
    media_path,
    media_root,
)

LOG = logging.getLogger(__name__)
LEASE = timedelta(seconds=15)
RECORDING_LEAD = timedelta(seconds=10)
SOURCE_RETRY = timedelta(seconds=8)
SEGMENT_SECONDS = 15


@dataclass(frozen=True)
class Plan:
    state: str
    channel_id: str | None = None
    language: str | None = None


def capture_plan(database, now):
    active = [rule for rule in database.watch_rules.find({"enabled": True}).sort("_id", 1)
              if active_at(rule, now) and rule["match_since"] <= now]
    if not active:
        return Plan("idle")
    rule = active[0]
    channel = rule["channel_id"]
    if is_draining(database, "recorder"):
        return Plan("paused_maintenance", channel)
    observed = database.recordings.find_one({"status": "recording", "channel_id": channel},
        {"asr_enabled": 1, "live_asr_enabled": 1, "live_state": 1, "live_epoch": 1, "claim_id": 1},
        sort=[("recording_started_at", -1)])
    if observed:
        reusing = (load_live_analysis(database)["live_asr_enabled"] and observed.get("asr_enabled", True)
                   and observed.get("live_asr_enabled", True) and observed.get("live_state") == "streaming"
                   and observed.get("live_epoch") == observed.get("claim_id") and observed.get("live_epoch")
                   and not is_draining(database, "asr"))
        return Plan("reuse_recording" if reusing else "recording_without_live_asr", channel)

    upcoming = now + RECORDING_LEAD
    if database.recordings.find_one({"$or": [
        {"status": "recording"},
        {"status": "queued", "scheduled_start": {"$lte": upcoming},
         "$or": [{"next_attempt_at": None}, {"next_attempt_at": {"$lte": upcoming}}],
         "$expr": {"$gt": [{"$ifNull": ["$scheduled_end", "$end_time"]}, now]}},
    ]}, {"_id": 1}):
        return Plan("paused_recording_priority", channel)
    if is_draining(database, "asr"):
        return Plan("paused_asr", channel)
    limit = now - timedelta(seconds=90)
    if (database.live_chunks.find_one({"state": "ready", "created_at": {"$lt": limit}}, {"_id": 1})
            or database.recordings.find_one({"status": "completed", "asr_enabled": {"$ne": False},
                                             "completed_at": {"$lt": limit}}, {"_id": 1})):
        return Plan("paused_asr_backlog", channel)
    return Plan("independent", channel, rule["language"])


def segment_rows(directory, offset=0):
    index = directory / "segments.csv"
    if not index.is_file():
        return
    # FFmpeg writes an entry after the segment muxer has finished writing a file.
    with index.open("rb") as handle:
        handle.seek(offset)
        while line := handle.readline():
            if not line.endswith(b"\n"):
                break
            fields = next(csv.reader([line.decode("ascii")]))
            if len(fields) != 3:
                continue
            filename, start, end = fields
            if (not filename.startswith("part-") or not filename.endswith(".ts")
                    or not filename[5:-3].isdecimal()):
                continue
            path = directory / filename
            try:
                first, last = float(start), float(end)
                size = path.stat().st_size
            except (OSError, ValueError):
                continue
            if size and math.isfinite(first) and math.isfinite(last) and 0 <= first < last:
                yield handle.tell(), int(filename[5:-3]), path, first, last, size


class Stream:
    def __init__(self, binary, source, directory):
        directory.mkdir()
        self.directory = directory
        self.epoch = directory.name
        self.started_at = datetime.now(UTC)
        self.highest_sequence = -1
        self.index_offset = 0
        self.source_id = source["source_id"]
        self.child = subprocess.Popen([
            binary, "-hide_banner", "-nostdin", "-loglevel", "error",
            "-rw_timeout", "6000000", "-i", source["url"],
            "-map", "0:v:0?", "-map", "0:a:0", "-c", "copy", "-f", "segment",
            "-segment_time", str(SEGMENT_SECONDS), "-reset_timestamps", "1",
            "-segment_list_type", "csv", "-segment_list", "segments.csv", "part-%09d.ts",
        ], cwd=directory, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, env=ffmpeg_environment(binary),
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)

    def stop(self):
        if self.child.poll() is None:
            self.child.terminate()
            try:
                self.child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait(timeout=2)


class Collector:
    def __init__(self, database, binary, root):
        self.db = database
        self.binary = binary
        self.root = root.resolve()
        self.token = uuid4().hex
        self.stream = None
        self.plan = None
        self.retry_after = datetime.min.replace(tzinfo=UTC)
        self.asr_resume_after = self.retry_after
        self.disk_paused = False
        self.failed_channel = None
        self.failed_sources = set()
        self.coverage = None

    def owner(self, now):
        return {"_id": "capture", "owner": self.token, "lease_until": {"$gt": now}}

    def renew(self, now):
        return self.db.watch_runtime.update_one({
            "_id": "capture", "$or": [
                {"owner": self.token, "lease_until": {"$gt": now}},
                {"owner": {"$ne": self.token}, "lease_until": {"$lte": now}},
                {"lease_until": None},
            ],
        }, {"$set": {"owner": self.token, "lease_until": now + LEASE}}).matched_count == 1

    def status(self, plan, now):
        changed = self.db.watch_runtime.update_one(self.owner(now), {"$set": {
            "state": plan.state, "channel_id": plan.channel_id, "updated_at": now,
        }})
        if not changed.matched_count:
            return
        if plan.state == "idle":
            self.coverage = None
            return
        label = (plan.state, plan.channel_id)
        if not self.coverage or self.coverage[0] != label:
            self.coverage = (label, uuid4().hex)
        self.db.watch_coverage.update_one({"_id": self.coverage[1]}, {"$set": {
            "state": plan.state, "channel_id": plan.channel_id, "through": now,
            "expires_at": now + timedelta(days=7),
        }, "$setOnInsert": {"start_at": now}}, upsert=True)

    def publish(self):
        stream = self.stream
        for position, seq, path, first, last, size in segment_rows(stream.directory, stream.index_offset):
            def write(session):
                # A successful write to the owner document fences this transaction
                # against a second worker acquiring the same capture slot.
                if not self.db.watch_runtime.update_one(
                    self.owner(datetime.now(UTC)), {"$inc": {"version": 1}}, session=session,
                ).matched_count:
                    return False
                now = datetime.now(UTC)
                backlog = self.db.watch_segments.count_documents({
                    "asr_state": {"$in": ["ready", "processing"]},
                    "end_at": {"$gte": now - timedelta(minutes=5)},
                }, limit=MAX_QUEUE, session=session)
                self.db.watch_segments.update_one({"_id": f"{stream.epoch}:{seq}"}, {"$setOnInsert": {
                    "epoch": stream.epoch, "seq": seq, "channel_id": self.plan.channel_id,
                    "language": self.plan.language, "relative_path": path.relative_to(self.root).as_posix(),
                    "start_at": stream.started_at + timedelta(seconds=first),
                    "end_at": stream.started_at + timedelta(seconds=last),
                    "media_start": first, "media_end": last, "size_bytes": size,
                    "asr_state": "ready" if backlog < MAX_QUEUE else "gap",
                    "asr_reason": None if backlog < MAX_QUEUE else "asr_queue_full", "asr_attempts": 0,
                }}, upsert=True, session=session)
                return True

            with self.db.client.start_session() as session:
                stored = session.with_transaction(write)
            if not stored:
                return
            stream.highest_sequence = seq
            stream.index_offset = position

    def finish(self, publish=False):
        if self.stream:
            stream = self.stream
            try:
                stream.stop()
                if publish:
                    self.publish()
            finally:
                self.stream = None
                self.plan = None
                if stream.child.poll() is not None:
                    for path in stream.directory.glob("part-*.ts"):
                        if int(path.stem[5:]) > stream.highest_sequence:
                            path.unlink(missing_ok=True)

    def trim(self, now, active_epoch):
        storage = load(self.db)
        cache_bytes = storage.cache_gib * GIB
        max_age = timedelta(minutes=storage.cache_minutes)
        rows = list(self.db.watch_segments.find().sort("end_at", 1))
        total = sum(row["size_bytes"] for row in rows)
        for row in rows:
            if total <= cache_bytes and row["end_at"] > now - max_age:
                break
            target = media_path(self.root, row["relative_path"])
            if media_refs.retire_file(self.db, target, self.root):
                self.db.watch_segments.delete_one({"_id": row["_id"]})
                self.db.media_readers.update_one({"_id": media_refs.key(target), "retired": True}, {"$set": {
                    "watch_expires_at": datetime.now(UTC) + timedelta(days=1),
                }})
                total -= row["size_bytes"]
        # Retire session manifests and orphaned fragments left by a stopped worker.
        cutoff = (now - max_age).timestamp()
        for directory in self.root.iterdir():
            if (not directory.is_dir() or directory.is_symlink() or len(directory.name) != 32
                    or not all(char in "0123456789abcdef" for char in directory.name)
                    or directory.name == active_epoch or directory.stat().st_mtime >= cutoff
                    or self.db.watch_segments.find_one({"epoch": directory.name}, {"_id": 1})):
                continue
            for path in directory.iterdir():
                if path.name == "segments.csv" or path.name.startswith("part-") and path.suffix == ".ts":
                    path.unlink(missing_ok=True)
            if not any(directory.iterdir()):
                directory.rmdir()
        return total, cache_bytes

    def tick(self, now):
        if not self.renew(now):
            self.finish()
            # A worker whose lease expired stops its child before taking the slot again.
            self.db.watch_runtime.update_one(
                {"_id": "capture", "owner": self.token, "lease_until": {"$lte": now}},
                {"$unset": {"owner": "", "lease_until": ""}},
            )
            return
        plan = capture_plan(self.db, now)
        if plan.state == "paused_asr_backlog":
            self.asr_resume_after = now + timedelta(seconds=15)
        elif plan.state == "independent" and now < self.asr_resume_after:
            plan = Plan("paused_asr_backlog", plan.channel_id)
        if self.stream and self.plan != plan:
            self.finish(publish=True)
        if self.stream and self.stream.child.poll() is not None:
            self.failed_channel = self.plan.channel_id
            self.failed_sources.add(self.stream.source_id)
            self.finish(publish=True)
            self.retry_after = now + SOURCE_RETRY
        free = shutil.disk_usage(self.root).free
        self.disk_paused = free <= RECORDING_RESERVE or (
            self.disk_paused and free <= RECORDING_RESERVE + GIB // 4)
        if self.disk_paused or plan.state != "independent":
            self.finish(publish=not self.disk_paused)
            self.trim(now, None)
            self.status(plan if plan.state != "independent" else Plan("paused_disk", plan.channel_id), now)
            return
        if self.stream:
            self.publish()
        active_epoch = self.stream.epoch if self.stream else None
        used, capacity = self.trim(now, active_epoch)
        if self.stream:
            unsealed = sum(path.stat().st_size for path in self.stream.directory.glob("part-*.ts")
                           if int(path.stem[5:]) > self.stream.highest_sequence)
            if used + unsealed >= capacity:
                self.finish()
                self.retry_after = now + SOURCE_RETRY
                self.status(Plan("paused_cache_limit", plan.channel_id), now)
                return
            state = "independent" if self.stream.highest_sequence >= 0 else "starting"
            self.status(Plan(state, plan.channel_id), now)
            return
        if now < self.retry_after:
            self.status(Plan("source_retry", plan.channel_id), now)
            return
        channel = self.db.channels.find_one({"channel_id": plan.channel_id})
        sources = candidates(self.db, channel) if channel and channel.get("enabled", True) else []
        if not sources:
            self.status(Plan("source_unavailable", plan.channel_id), now)
            return
        if plan.channel_id != self.failed_channel:
            self.failed_sources.clear()
        source = next((item for item in sources if item["source_id"] not in self.failed_sources), None)
        if source is None:
            self.failed_sources.clear()
            source = sources[0]
        if not self.renew(datetime.now(UTC)):
            return
        self.stream = Stream(self.binary, source, self.root / uuid4().hex)
        self.plan = plan
        self.status(Plan("starting", plan.channel_id), now)

    def run(self, stop):
        self.root.mkdir(parents=True, exist_ok=True)
        prepare_lock(self.db, "capture")
        self.db.watch_segments.create_index([("end_at", 1)])
        self.db.watch_segments.create_index([("epoch", 1), ("seq", 1)])
        self.db.watch_segments.create_index([("asr_state", 1), ("start_at", 1)])
        self.db.watch_segments.create_index([("asr_state", 1), ("done_at", 1)])
        self.db.watch_coverage.create_index("expires_at", expireAfterSeconds=0)
        self.db.media_readers.create_index("watch_expires_at", expireAfterSeconds=0)
        try:
            while not stop.is_set():
                try:
                    with timeout(4):
                        self.tick(datetime.now(UTC))
                except Exception as error:
                    self.finish()
                    LOG.warning("watch capture suspended error=%s", type(error).__name__)
                stop.wait(1)
        finally:
            self.finish()
            self.db.watch_runtime.update_one({"_id": "capture", "owner": self.token}, {"$unset": {
                "owner": "", "lease_until": "",
            }, "$set": {"state": "stopped", "updated_at": datetime.now(UTC)}})


def run(database, resolve_binary, stop):
    try:
        Collector(database, resolve_binary(), media_root()).run(stop)
    except Exception as error:
        # Optional capture must never prevent the normal recorder starting or stopping.
        LOG.warning("watch capture unavailable error=%s", type(error).__name__)
