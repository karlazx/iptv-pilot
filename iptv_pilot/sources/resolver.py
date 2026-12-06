"""Pure source-resolution helpers shared by web, recorder and scripts.

The module deliberately performs no I/O: callers decide what "usable" means and
persist the resulting active pointer themselves.  That keeps live playback
(which can try a source without an extra request) and the recorder (which just
needs the current source) on the same selection rules.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from iptv_pilot.settings import load_recording_runtime

LOG = logging.getLogger(__name__)


class SourceUnavailable(RuntimeError):
    """No enabled source could serve the request."""


def retry_after_seconds(database=None) -> float:
    return max(10.0, float(load_recording_runtime(database)["source_primary_retry_seconds"]))


def fail_threshold(database=None) -> int:
    return max(1, int(load_recording_runtime(database)["source_primary_fail_threshold"]))


def sources_for(database, channel: dict | None) -> list[dict]:
    if not channel or not channel.get("channel_id"):
        return []
    return list(database.sources.find({"channel_id": channel["channel_id"]}))


def _seconds_since(value: Any) -> float | None:
    if not value:
        return None
    try:
        return time.time() - value.timestamp()
    except AttributeError:
        return None


def retry_due(channel: dict, database=None) -> bool:
    """True when a channel in fallback state should probe its primary again."""
    age = _seconds_since(channel.get("primary_retry_at"))
    return age is None or age >= retry_after_seconds(database)


def candidates(database, channel: dict) -> list[dict]:
    """Ordered list of sources to try for playback.

    ``locked_primary`` (default) starts at the current active source.  When the
    active source is a fallback and the retry interval has elapsed, the locked
    primary is probed first so a recovered primary is restored immediately.
    """
    from iptv_pilot.sources.models import (
        ordered_sources,
        policy_for_channel,
        resolve_active,
        resolve_preferred,
    )

    rows = sources_for(database, channel)
    if not rows:
        return []
    policy = policy_for_channel(channel)
    preferred = resolve_preferred(rows, channel)
    active = resolve_active(rows, channel)
    enabled = ordered_sources(rows)

    if policy == "manual":
        return [preferred] if preferred else []

    head: list[dict] = []
    if active:
        head.append(active)
    if preferred and preferred.get("source_id") not in {row.get("source_id") for row in head}:
        if active and active.get("source_id") != preferred.get("source_id") and retry_due(channel, database):
            head.insert(0, preferred)
        else:
            head.append(preferred)
    for row in enabled:
        if row.get("source_id") not in {item.get("source_id") for item in head}:
            head.append(row)
    return head


MIN_HEALTH_SAMPLES = 4


def _in_early_exit_cooldown(source: dict) -> bool:
    cooldown = source.get("early_exit_cooldown_until")
    if not cooldown:
        return False
    try:
        return cooldown.timestamp() > time.time()
    except AttributeError:
        return False


def _health_stats(source: dict) -> tuple[int, int]:
    health = source.get("recording_health") or {}
    attempts = int(health.get("attempts") or 0)
    if attempts <= 0 or health.get("score") is None:
        return 0, 80
    return attempts, int(health["score"])


def is_recording_degraded(source: dict, min_score: int = 70) -> bool:
    """True when a source is in early-exit cooldown or has sustained low recording health."""
    if _in_early_exit_cooldown(source):
        return True
    attempts, score = _health_stats(source)
    return attempts >= MIN_HEALTH_SAMPLES and score < min_score


def recording_candidates(database, channel: dict) -> list[dict]:
    """Return ordered sources for recording/watch, demoting cooled-down or flaky sources."""
    from iptv_pilot.sources.models import (
        ordered_sources,
        policy_for_channel,
        resolve_active,
        resolve_preferred,
    )

    rows = sources_for(database, channel)
    if not rows:
        return []
    policy = policy_for_channel(channel)
    if policy == "manual":
        preferred = resolve_preferred(rows, channel)
        return [preferred] if preferred else []

    active = resolve_active(rows, channel)
    ordered = ordered_sources(rows)
    if not ordered:
        return [active] if active else []

    min_score = int(load_recording_runtime(database)["source_min_health_score"])
    active_id = active.get("source_id") if active else None
    ranked = [active] if active else []
    for row in ordered:
        if row.get("source_id") != active_id:
            ranked.append(row)

    healthy: list[dict] = []
    degraded: list[dict] = []
    for index, row in enumerate(ranked):
        if is_recording_degraded(row, min_score):
            degraded.append((index, row))
        else:
            healthy.append(row)

    degraded.sort(
        key=lambda item: (
            1 if _in_early_exit_cooldown(item[1]) else 0,
            -_health_stats(item[1])[1],
            item[0],
        )
    )
    return healthy + [row for _, row in degraded]


def resolve_recording_source(database, channel: dict) -> dict:
    """Return the source a recording should pin at start time.

    When the active source is in early-exit cooldown or has sustained low
    recording health and the channel is not manually pinned, prefer the
    highest-ranked healthy alternative source.
    """
    ordered = recording_candidates(database, channel)
    if not ordered:
        raise SourceUnavailable("该频道没有可用的直播源")
    return ordered[0]


def mark_active(database, channel: dict, source: dict, state: str) -> None:
    """Persist the active pointer and mirror legacy channel fields."""
    from iptv_pilot.sources.models import channel_update_for_source

    database.channels.update_one(
        {"channel_id": channel["channel_id"]},
        channel_update_for_source(channel, source, state=state),
    )
    channel["active_source_id"] = source.get("source_id")
    channel["active_state"] = state
    channel["m3u_url"] = source.get("url")


def mark_retry_probe(database, channel: dict) -> None:
    from iptv_pilot.sources.models import now

    stamp = now()
    database.channels.update_one(
        {"channel_id": channel["channel_id"]},
        {"$set": {"primary_retry_at": stamp}},
    )
    channel["primary_retry_at"] = stamp


def record_success(database, source: dict, quality: dict | None = None) -> None:
    from iptv_pilot.sources.models import now

    update: dict[str, Any] = {"last_ok_at": now(), "last_error": None, "fail_count": 0}
    if quality is not None:
        update["quality"] = quality
    database.sources.update_one({"source_id": source["source_id"]}, {"$set": update})


def record_failure(database, source: dict, error: str, quality: dict | None = None) -> None:
    from iptv_pilot.sources.models import now

    update: dict[str, Any] = {"last_error": str(error)[:500], "last_fail_at": now()}
    if quality is not None:
        update["quality"] = quality
    database.sources.update_one(
        {"source_id": source["source_id"]},
        {"$set": update, "$inc": {"fail_count": 1}},
    )
