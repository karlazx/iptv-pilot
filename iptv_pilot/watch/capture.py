"""Own bounded independent captures and yield connections to scheduled recordings."""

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
from iptv_pilot.sources.resolver import recording_candidates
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
QUEUE_PER_CHANNEL = 16


@dataclass(frozen=True)
class Plan:
    state: str
    channel_id: str | None = None
    language: str | None = None


def capture_plans(database, now, limit=None) -> list[Plan]:
    """Return up to ``limit`` per-channel watch capture plans for active rules."""
    storage = load(database)
    cap = max(1, int(limit if limit is not None else storage.max_concurrent_channels))
    pause_on_other = storage.pause_on_other_recording
    active_by_channel: list[dict] = []
    seen: set[str] = set()
    for rule in database.watch_rules.find({"enabled": True}).sort("_id", 1):
        if not (active_at(rule, now) and rule["match_since"] <= now):
            continue
        channel = rule["channel_id"]
        if channel in seen:
            continue
        seen.add(channel)
        active_by_channel.append(rule)
        if len(active_by_channel) >= cap:
            break
    if not active_by_channel:
        return [Plan("idle")]

    draining_recorder = is_draining(database, "recorder")
    draining_asr = is_draining(database, "asr")
    live_asr_enabled = load_live_analysis(database)["live_asr_enabled"]
    upcoming = now + RECORDING_LEAD
    any_recording = bool(pause_on_other and database.recordings.find_one({"$or": [
        {"status": "recording"},
        {"status": "queued", "scheduled_start": {"$lte": upcoming},
         "$or": [{"next_attempt_at": None}, {"next_attempt_at": {"$lte": upcoming}}],
         "$expr": {"$gt": [{"$ifNull": ["$scheduled_end", "$end_time"]}, now]}},
    ]}, {"_id": 1}))
    limit_ts = now - timedelta(seconds=90)
    asr_backlog = bool(
        database.live_chunks.find_one({"state": "ready", "created_at": {"$lt": limit_ts}}, {"_id": 1})
        or database.recordings.find_one(
            {"status": "completed", "asr_enabled": {"$ne": False}, "completed_at": {"$lt": limit_ts}},
            {"_id": 1},
        )
    )

    plans: list[Plan] = []
    for rule in active_by_channel:
        channel = rule["channel_id"]
        if draining_recorder:
            plans.append(Plan("paused_maintenance", channel))
            continue
        observed = database.recordings.find_one(
            {"status": "recording", "channel_id": channel},
            {"asr_enabled": 1, "live_asr_enabled": 1, "live_state": 1, "live_epoch": 1, "claim_id": 1},
            sort=[("recording_started_at", -1)],
        )
        if observed:
            reusing = (
                live_asr_enabled
                and observed.get("asr_enabled", True)
                and observed.get("live_asr_enabled", True)
                and observed.get("live_state") == "streaming"
                and observed.get("live_epoch") == observed.get("claim_id")
                and observed.get("live_epoch")
                and not draining_asr
            )
            plans.append(Plan("reuse_recording" if reusing else "recording_without_live_asr", channel))
            continue
        if any_recording:
            plans.append(Plan("paused_recording_priority", channel))
            continue
        if draining_asr:
            plans.append(Plan("paused_asr", channel))
            continue
        if asr_backlog:
            plans.append(Plan("paused_asr_backlog", channel))
            continue
        plans.append(Plan("independent", channel, rule["language"]))
    return plans


def capture_plan(database, now) -> Plan:
    """Backward-compatible helper returning the primary channel plan."""
    return capture_plans(database, now, limit=1)[0]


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
        self.streams: dict[str, Stream] = {}
        self.plans: dict[str, Plan] = {}
        self.retry_after: dict[str, datetime] = {}
        self.failed_sources: dict[str, set[str]] = {}
        self.coverages: dict[str, tuple[tuple[str, str | None], str]] = {}
        self.asr_resume_after = datetime.min.replace(tzinfo=UTC)
        self.disk_paused = False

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

    def status_many(self, plans: list[Plan], now):
        primary = plans[0] if plans else Plan("idle")
        channels_payload = [
            {"channel_id": p.channel_id, "state": p.state}
            for p in plans if p.channel_id
        ]
        changed = self.db.watch_runtime.update_one(self.owner(now), {"$set": {
            "state": primary.state,
            "channel_id": primary.channel_id,
            "channels": channels_payload,
            "updated_at": now,
        }})
        if not changed.matched_count:
            return
        active_channels = {p.channel_id for p in plans if p.channel_id and p.state != "idle"}
        for stale_ch in list(self.coverages):
            if stale_ch not in active_channels:
                self.coverages.pop(stale_ch, None)
        for plan in plans:
            if plan.state == "idle" or not plan.channel_id:
                continue
            label = (plan.state, plan.channel_id)
            current = self.coverages.get(plan.channel_id)
            if not current or current[0] != label:
                current = (label, uuid4().hex)
                self.coverages[plan.channel_id] = current
            self.db.watch_coverage.update_one({"_id": current[1]}, {"$set": {
                "state": plan.state, "channel_id": plan.channel_id, "through": now,
                "expires_at": now + timedelta(days=7),
            }, "$setOnInsert": {"start_at": now}}, upsert=True)

    def publish(self, channel_id: str, max_queue: int = MAX_QUEUE):
        stream = self.streams.get(channel_id)
        plan = self.plans.get(channel_id)
        if not stream or not plan:
            return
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
                }, limit=max_queue, session=session)
                self.db.watch_segments.update_one({"_id": f"{stream.epoch}:{seq}"}, {"$setOnInsert": {
                    "epoch": stream.epoch, "seq": seq, "channel_id": plan.channel_id,
                    "language": plan.language, "relative_path": path.relative_to(self.root).as_posix(),
                    "start_at": stream.started_at + timedelta(seconds=first),
                    "end_at": stream.started_at + timedelta(seconds=last),
                    "media_start": first, "media_end": last, "size_bytes": size,
                    "asr_state": "ready" if backlog < max_queue else "gap",
                    "asr_reason": None if backlog < max_queue else "asr_queue_full", "asr_attempts": 0,
                }}, upsert=True, session=session)
                return True

            with self.db.client.start_session() as session:
                stored = session.with_transaction(write)
            if not stored:
                return
            stream.highest_sequence = seq
            stream.index_offset = position

    def finish_channel(self, channel_id: str, publish: bool = False, max_queue: int = MAX_QUEUE):
        stream = self.streams.get(channel_id)
        if not stream:
            return
        try:
            stream.stop()
            if publish:
                self.publish(channel_id, max_queue=max_queue)
        finally:
            self.streams.pop(channel_id, None)
            self.plans.pop(channel_id, None)
            if stream.child.poll() is not None:
                for path in stream.directory.glob("part-*.ts"):
                    if int(path.stem[5:]) > stream.highest_sequence:
                        path.unlink(missing_ok=True)

    def finish(self, publish: bool = False, max_queue: int = MAX_QUEUE):
        for channel_id in list(self.streams):
            self.finish_channel(channel_id, publish=publish, max_queue=max_queue)

    def trim(self, now, active_epochs: set[str] | None = None):
        active_epochs = active_epochs or set()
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
                    or directory.name in active_epochs or directory.stat().st_mtime >= cutoff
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

        storage = load(self.db)
        limit = storage.max_concurrent_channels
        max_queue = max(MAX_QUEUE, QUEUE_PER_CHANNEL * limit)
        raw_plans = capture_plans(self.db, now, limit=limit)

        if any(p.state == "paused_asr_backlog" for p in raw_plans):
            self.asr_resume_after = now + timedelta(seconds=15)
        plans: list[Plan] = []
        for p in raw_plans:
            if p.state == "independent" and now < self.asr_resume_after:
                plans.append(Plan("paused_asr_backlog", p.channel_id))
            else:
                plans.append(p)

        desired_independent = {p.channel_id: p for p in plans if p.state == "independent" and p.channel_id}
        # Stop streams that are no longer desired or whose plan changed.
        for ch in list(self.streams):
            if ch not in desired_independent or self.plans.get(ch) != desired_independent[ch]:
                self.finish_channel(ch, publish=True, max_queue=max_queue)

        # Detect exited child processes per channel.
        for ch, stream in list(self.streams.items()):
            if stream.child.poll() is not None:
                self.failed_sources.setdefault(ch, set()).add(stream.source_id)
                self.finish_channel(ch, publish=True, max_queue=max_queue)
                self.retry_after[ch] = now + SOURCE_RETRY

        # Clean failure state for channels no longer in any active plan.
        planned_channels = {p.channel_id for p in plans if p.channel_id}
        for stale in list(self.failed_sources):
            if stale not in planned_channels:
                self.failed_sources.pop(stale, None)
                self.retry_after.pop(stale, None)

        free = shutil.disk_usage(self.root).free
        self.disk_paused = free <= RECORDING_RESERVE or (
            self.disk_paused and free <= RECORDING_RESERVE + GIB // 4)
        if self.disk_paused:
            self.finish(publish=False, max_queue=max_queue)
            self.trim(now, set())
            reported = [
                Plan("paused_disk", p.channel_id) if p.state == "independent" else p
                for p in plans
            ]
            self.status_many(reported, now)
            return

        if not desired_independent:
            self.finish(publish=True, max_queue=max_queue)
            self.trim(now, set())
            self.status_many(plans, now)
            return

        for ch in list(self.streams):
            self.publish(ch, max_queue=max_queue)

        active_epochs = {s.epoch for s in self.streams.values()}
        used, capacity = self.trim(now, active_epochs)
        unsealed = sum(
            path.stat().st_size
            for stream in self.streams.values()
            for path in stream.directory.glob("part-*.ts")
            if int(path.stem[5:]) > stream.highest_sequence
        )
        if used + unsealed >= capacity:
            self.finish(publish=False, max_queue=max_queue)
            for ch in desired_independent:
                self.retry_after[ch] = now + SOURCE_RETRY
            reported = [
                Plan("paused_cache_limit", p.channel_id) if p.state == "independent" else p
                for p in plans
            ]
            self.status_many(reported, now)
            return

        reported: list[Plan] = []
        for plan in plans:
            if plan.state != "independent" or not plan.channel_id:
                reported.append(plan)
                continue
            ch = plan.channel_id
            existing = self.streams.get(ch)
            if existing:
                state = "independent" if existing.highest_sequence >= 0 else "starting"
                reported.append(Plan(state, ch))
                continue
            if now < self.retry_after.get(ch, datetime.min.replace(tzinfo=UTC)):
                reported.append(Plan("source_retry", ch))
                continue
            channel = self.db.channels.find_one({"channel_id": ch})
            sources = recording_candidates(self.db, channel) if channel and channel.get("enabled", True) else []
            if not sources:
                reported.append(Plan("source_unavailable", ch))
                continue
            failed = self.failed_sources.setdefault(ch, set())
            source = next((item for item in sources if item["source_id"] not in failed), None)
            if source is None:
                failed.clear()
                source = sources[0]
            if not self.renew(datetime.now(UTC)):
                return
            self.streams[ch] = Stream(self.binary, source, self.root / uuid4().hex)
            self.plans[ch] = plan
            reported.append(Plan("starting", ch))

        self.status_many(reported, now)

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
            }, "$set": {"state": "stopped", "channels": [], "updated_at": datetime.now(UTC)}})


def run(database, resolve_binary, stop):
    try:
        Collector(database, resolve_binary(), media_root()).run(stop)
    except Exception as error:
        # Optional capture must never prevent the normal recorder starting or stopping.
        LOG.warning("watch capture unavailable error=%s", type(error).__name__)
