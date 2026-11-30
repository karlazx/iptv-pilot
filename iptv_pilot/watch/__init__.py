"""Private live content watch."""

import os

from pymongo.errors import DuplicateKeyError


def enabled():
    return os.getenv("WATCH_ENABLED", "").strip().lower() in {"1", "true", "yes"}


def prepare_lock(database, name):
    # Seed the lock outside a transaction so concurrent first use can converge.
    try:
        database.watch_runtime.update_one({"_id": name}, {"$setOnInsert": {"version": 0}}, upsert=True)
    except DuplicateKeyError:
        return
