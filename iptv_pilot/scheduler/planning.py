"""Bounded look-ahead plans; only near-term work is enqueued."""

import os
from datetime import timedelta

from iptv_pilot.scheduler.rules import occurrences, resolve_windows
from iptv_pilot.settings import load_catchup, load_recording_runtime


def _overlap_ratio(start_a, end_a, start_b, end_b) -> float:
    dur_a = (end_a - start_a).total_seconds()
    dur_b = (end_b - start_b).total_seconds()
    shorter = min(dur_a, dur_b)
    if shorter <= 0:
        return 0.0
    overlap = (min(end_a, end_b) - max(start_a, start_b)).total_seconds()
    return max(0.0, overlap) / shorter


def find_duplicate_subscription(candidate: dict, others: list[dict], now) -> dict | None:
    """Detect duplicate keyword subscriptions or heavily overlapping channel schedules."""
    if not candidate.get("enabled", True):
        return None
    match_type = candidate.get("match_type")
    if match_type == "keyword":
        kw = (candidate.get("keyword") or "").strip().casefold()
        ch = candidate.get("channel_id") or ""
        if not kw:
            return None
        for other in others:
            if not other.get("enabled", True) or other.get("match_type") != "keyword":
                continue
            if (other.get("channel_id") or "") == ch and (other.get("keyword") or "").strip().casefold() == kw:
                return other
        return None
    if match_type == "channel_schedule":
        ch = candidate.get("channel_id") or ""
        horizon = now + timedelta(days=7)
        cand_windows = list(occurrences({**candidate, "name": candidate.get("name") or ""}, now, horizon))
        if not cand_windows:
            return None
        for other in others:
            if not other.get("enabled", True) or other.get("match_type") != "channel_schedule":
                continue
            if (other.get("channel_id") or "") != ch:
                continue
            other_windows = list(occurrences({**other, "name": other.get("name") or ""}, now, horizon))
            for a in cand_windows:
                for b in other_windows:
                    if _overlap_ratio(a["start_time"], a["end_time"], b["start_time"], b["end_time"]) >= 0.8:
                        return other
    return None


def _merge_overlapping_planned(planned: dict, due: set, threshold: float = 0.7) -> None:
    """Collapse heavily overlapping same-channel pending recordings into one."""
    by_channel: dict[str, list[tuple]] = {}
    for key in planned:
        by_channel.setdefault(key[0], []).append(key)
    for ch, keys in by_channel.items():
        keys.sort(key=lambda item: item[1])
        kept: list[tuple] = []
        for key in keys:
            cur = planned[key]
            merged = False
            for prev_key in reversed(kept):
                prev = planned[prev_key]
                if _overlap_ratio(prev["start_time"], prev["end_time"], cur["start_time"], cur["end_time"]) < threshold:
                    continue
                # Never drop an already-persisted recording row if merging two DB rows.
                if "_id" in prev and "_id" in cur:
                    continue
                if "_id" in cur and "_id" not in prev:
                    # Prefer keeping the already-persisted recording.
                    for sid in prev.get("subscription_ids") or []:
                        if sid not in cur.setdefault("subscription_ids", []):
                            cur["subscription_ids"].append(sid)
                    planned.pop(prev_key, None)
                    due.discard(prev_key)
                    kept.remove(prev_key)
                    break
                # Merge cur into prev.
                for sid in cur.get("subscription_ids") or []:
                    if sid not in prev.setdefault("subscription_ids", []):
                        prev["subscription_ids"].append(sid)
                if "_id" not in prev:
                    prev["end_time"] = max(prev["end_time"], cur["end_time"])
                    prev["scheduled_end"] = max(prev["scheduled_end"], cur["scheduled_end"])
                    if key in due:
                        due.add(prev_key)
                planned.pop(key, None)
                due.discard(key)
                merged = True
                break
            if not merged:
                kept.append(key)


def build_plan(database, now, horizon):
    from iptv_pilot.scheduler.main import matches

    subscriptions = list(database.subscriptions.find({"enabled": True}))
    enabled_rows = list(
        database.channels.find(
            {"enabled": True, "disabled": {"$ne": True}, "m3u_url": {"$exists": True}},
            {"channel_id": 1, "catchup": 1},
        )
    )
    enabled = {row["channel_id"] for row in enabled_rows}
    planned, due = {}, set()
    runtime = load_recording_runtime(database)
    catchup_cfg = load_catchup(database)
    catchup_global_enabled = bool(catchup_cfg.get("enabled", True))
    catchup_settle = max(0, int(catchup_cfg.get("settle_seconds", 120)))
    catchup_ready = {
        row["channel_id"]
        for row in enabled_rows
        if catchup_global_enabled
        and isinstance(row.get("catchup"), dict)
        and row["catchup"].get("enabled")
        and row["catchup"].get("health") != "auth_expired"
    }
    pre = int(runtime["pre_roll_seconds"])
    post = int(runtime["post_roll_seconds"])

    def add(subscription, programme, enqueue):
        if programme["channel_id"] not in enabled:
            return
        key = (programme["channel_id"], programme["start_time"])
        policy = subscription.get("capture_policy") or "prefer_catchup"
        wants_catchup = policy != "live_only" and programme["channel_id"] in catchup_ready
        sched_start = programme["start_time"] - timedelta(seconds=pre)
        sched_end = programme["end_time"] + timedelta(seconds=subscription.get("post_roll_seconds") or post)
        if key not in planned:
            doc = {
                "subscription_id": subscription["_id"], "subscription_ids": [],
                "channel_id": programme["channel_id"], "program_title": programme["title"],
                "start_time": programme["start_time"], "end_time": programme["end_time"],
                "scheduled_start": sched_start,
                "scheduled_end": sched_end,
                "schedule_kind": programme.get("schedule_kind", "epg"),
                "capture_mode": "catchup" if wants_catchup else "live",
                "status": "queued", "retry_count": 0, "created_at": now,
                **{k: subscription.get(k, default) for k, default in (
                    ("asr_enabled", True), ("live_asr_enabled", True), ("asr_model", "small"),
                    ("llm_enabled", True), ("push_enabled", True), ("auto_bookmark", False))},
            }
            if wants_catchup:
                doc["eligible_at"] = sched_end + timedelta(seconds=catchup_settle)
                doc["live_asr_enabled"] = False
            planned[key] = doc
        value = planned[key]
        if subscription["_id"] not in value["subscription_ids"]:
            value["subscription_ids"].append(subscription["_id"])
        value["end_time"] = max(value["end_time"], programme["end_time"])
        value["scheduled_end"] = max(value["scheduled_end"], sched_end)
        # If any matching subscription explicitly requests live_only, use live mode.
        if policy == "live_only" and value.get("capture_mode") == "catchup":
            value["capture_mode"] = "live"
            value.pop("eligible_at", None)
            value["live_asr_enabled"] = subscription.get("live_asr_enabled", True)
        elif value.get("capture_mode") == "catchup":
            value["eligible_at"] = value["scheduled_end"] + timedelta(seconds=catchup_settle)
        if enqueue:
            due.add(key)

    for sub in subscriptions:
        if sub.get("match_type") == "channel_schedule":
            for event in occurrences(sub, now, now+timedelta(days=1)):
                add(sub, event, event["start_time"]-timedelta(seconds=pre) <= horizon)
    if not subscriptions:
        return [], []
    for event in database.epg_programs.find({"start_time": {"$gte": now, "$lte": horizon}},
                                            {"channel_id": 1, "start_time": 1, "end_time": 1, "title": 1, "description": 1}):
        for sub in subscriptions:
            if matches(sub, event, os.getenv("TZ", "Asia/Shanghai")):
                add(sub, event, True)
    if not due:
        return [], []
    channels = list({key[0] for key in due})
    finish = max(planned[key]["end_time"] for key in due)+timedelta(minutes=10)
    # Look only around channels with imminent work, rather than loading a full
    # day of every channel on each scheduler tick.
    for event in database.epg_programs.find({"channel_id": {"$in": channels},
            "start_time": {"$gte": now, "$lte": finish}},
            {"channel_id": 1, "start_time": 1, "end_time": 1, "title": 1, "description": 1}):
        for sub in subscriptions:
            if matches(sub, event, os.getenv("TZ", "Asia/Shanghai")):
                add(sub, event, False)
    current = list(database.recordings.find({"channel_id": {"$in": channels}, "status": {"$in": ["queued", "recording"]},
        "scheduled_end": {"$gt": now}, "start_time": {"$lte": finish}},
        {"channel_id": 1, "program_title": 1, "start_time": 1, "end_time": 1, "scheduled_start": 1,
         "scheduled_end": 1, "status": 1, "subscription_ids": 1, "requested_start": 1, "requested_end": 1,
         "capture_mode": 1}))
    for row in current:
        planned[(row["channel_id"], row["start_time"])] = row
    _merge_overlapping_planned(planned, due)
    resolved = resolve_windows(list(planned.values()))
    return [r for r in resolved if (r["channel_id"], r["start_time"]) in due and "_id" not in r], \
        [r for r in resolved if "_id" in r and r["status"] == "queued"]
