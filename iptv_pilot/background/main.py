"""Independent periodic jobs sharing one interpreter and MongoDB client."""

import logging
import os
import signal
import threading
from datetime import UTC, datetime
from pathlib import Path

from iptv_pilot import __version__
from iptv_pilot.common.db import configure_logging, connect_database
from iptv_pilot.common.runtime import is_draining
from iptv_pilot.settings import (
    load_epg,
    load_llm,
    load_push_runtime,
    load_recording_runtime,
    load_stream_quality,
)
from iptv_pilot.watch import enabled as watch_enabled

LOG = logging.getLogger(__name__)
WATCH_JOBS = {"watch", "watch-delivery", "watch-evidence", "watch-enrichment"}


def jobs(database):
    from iptv_pilot.epg_engine.main import ingest_once
    from iptv_pilot.llm.main import run_once as llm
    from iptv_pilot.push.main import run_once as push
    from iptv_pilot.scheduler.main import schedule_once
    from scripts.channels.refresh_stream_quality import run_once as quality
    from scripts.channels.seed_channels import parse_m3u, sync_channels

    last_mtime = None

    def sync():
        nonlocal last_mtime
        path = Path(os.getenv("M3U_PATH", "/data/m3u/result.m3u"))
        if not path.is_file():
            return
        mtime = path.stat().st_mtime_ns
        if mtime == last_mtime:
            return
        rows = {}
        for row in parse_m3u(path):
            rows.setdefault(row["channel_id"], []).append(row)
        if rows:
            sync_channels(database, rows)
        last_mtime = mtime

    def seconds(key, default, minimum=5):
        return max(minimum, float(os.getenv(key, default)))

    def stream_quality_once():
        sq = load_stream_quality(database)
        if not sq.get("enabled", True):
            return
        quality(
            int(sq["sample_count"]),
            float(sq["timeout_seconds"]),
            int(sq["workers"]),
            database=database,
            enabled=bool(sq.get("enabled", True)),
            pause_during_recording=bool(sq.get("pause_during_recording", True)),
            only_auto_channels=bool(sq.get("only_auto_channels", True)),
            skip_udpxy=bool(sq.get("skip_udpxy", True)),
            per_host_delay_seconds=float(sq.get("per_host_delay_seconds", 2.0)),
        )

    available = {
        "scheduler": (lambda: schedule_once(database),
                      lambda: float(load_recording_runtime(database)["scheduler_interval_seconds"])),
        "epg-engine": (lambda: ingest_once(database),
                       lambda: float(load_epg(database)["refresh_minutes"]) * 60),
        "stream-quality": (stream_quality_once,
                           lambda: float(load_stream_quality(database)["interval_seconds"])),
        "llm": (lambda: llm(database), lambda: float(load_llm(database)["poll_seconds"])),
        "push": (lambda: push(database), lambda: float(load_push_runtime(database)["poll_seconds"])),
        "channel-sync": (sync, seconds("CHANNEL_SYNC_INTERVAL_SECONDS", "300", 30)),
    }
    if watch_enabled():
        from iptv_pilot.recorder.main import _ffmpeg_executable
        from iptv_pilot.watch import delivery, enrichment, evidence, recordings

        match_ready = False
        delivery_ready = False
        evidence_ready = False

        def match_watch():
            nonlocal match_ready
            if not match_ready:
                recordings.setup(database)
                enrichment.setup(database)
                match_ready = True
            recordings.run_once(database, delivery.reserve)

        def send_watch():
            nonlocal delivery_ready
            if not delivery_ready:
                delivery.setup(database)
                delivery_ready = True
            delivery.send_once(database, datetime.now(UTC))

        def save_evidence():
            nonlocal evidence_ready
            if not evidence_ready:
                evidence.setup(database)
                evidence_ready = True
            evidence.run_once(database, _ffmpeg_executable())

        def enrich_watch():
            enrichment.run_once(database)

        interval = seconds("WATCH_POLL_SECONDS", "5")
        available["watch"] = (match_watch, interval)
        available["watch-delivery"] = (send_watch, interval)
        available["watch-evidence"] = (save_evidence, interval)
        available["watch-enrichment"] = (enrich_watch, interval)
    from iptv_pilot.extensions import load_host

    for name, run, interval in load_host().workers:
        if name in available:
            raise RuntimeError(f"extension worker duplicates built-in job {name}")

        def bound(run=run):
            return run(database)

        available[name] = (bound, interval)
    return available


def periodic(database, name, job, interval, stop):
    while not stop.is_set():
        if is_draining(database, "background") or is_draining(database, name):
            stop.wait(1)
            continue
        database.runtime_jobs.update_one({"_id": name}, {"$set": {
            "active": True, "host_service": "background", "version": __version__,
            "started_at": datetime.now(UTC), "last_error": None}}, upsert=True)
        try:
            from iptv_pilot.settings.catalog import apply_outbound_proxy

            apply_outbound_proxy(database)
            job()
            database.runtime_jobs.update_one({"_id": name}, {"$set": {
                "last_success_at": datetime.now(UTC)}})
        except Exception as error:
            database.runtime_jobs.update_one({"_id": name}, {"$set": {
                "last_error": type(error).__name__, "last_error_at": datetime.now(UTC)}})
            LOG.exception("background job failed name=%s", name)
        finally:
            database.runtime_jobs.update_one({"_id": name}, {"$set": {"active": False}})
        delay = interval() if callable(interval) else interval
        stop.wait(delay)


def main():
    configure_logging()
    # Keep signed upstream URLs out of INFO request logs in compact mode.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if "split" in os.getenv("RUNTIME_PROFILES", "").split(","):
        raise RuntimeError("compact and split profiles must not run together")
    database = connect_database()
    available = jobs(database)
    configured = os.getenv("BACKGROUND_JOBS", "").strip()
    requested = {name.strip() for name in configured.split(",")} if configured else set(available)
    if not requested <= (available.keys() | WATCH_JOBS):
        raise ValueError("unknown BACKGROUND_JOBS entry")
    requested &= available.keys()
    database.runtime_jobs.update_many({"host_service": "background"}, {"$set": {"active": False}})
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    threads = [threading.Thread(target=periodic,
               args=(database, name, *available[name], stop), name=name) for name in sorted(requested)]
    for thread in threads:
        thread.start()
    while not stop.wait(1):
        if any(not thread.is_alive() for thread in threads):
            stop.set()
            raise RuntimeError("a background scheduler thread exited unexpectedly")
    for thread in threads:
        thread.join()


if __name__ == "__main__":
    main()
