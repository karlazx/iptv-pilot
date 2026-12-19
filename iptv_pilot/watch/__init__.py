"""Private live content watch."""

import os
from datetime import UTC, datetime, timedelta

from pymongo.errors import DuplicateKeyError

ENRICHMENT_DEADLINE = timedelta(seconds=90)
ENRICHMENT_GRACE = timedelta(seconds=30)


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def enrichment_deadline(first_at: datetime, ready_at: datetime | None = None) -> datetime:
    """Return hard enrichment deadline guaranteeing at least 30s grace after ``ready_at``."""
    base = _as_utc(first_at) + ENRICHMENT_DEADLINE
    if isinstance(ready_at, datetime):
        return max(base, _as_utc(ready_at) + ENRICHMENT_GRACE)
    return base


def enabled():
    return os.getenv("WATCH_ENABLED", "").strip().lower() in {"1", "true", "yes"}


def prepare_lock(database, name):
    # Seed the lock outside a transaction so concurrent first use can converge.
    try:
        database.watch_runtime.update_one({"_id": name}, {"$setOnInsert": {"version": 0}}, upsert=True)
    except DuplicateKeyError:
        return
