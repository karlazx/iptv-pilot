"""Global storage limits and paths for the private watch media volume."""

import os
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, Field

GIB = 1024**3
RECORDING_RESERVE = 2 * GIB


class Storage(BaseModel):
    cache_minutes: int = Field(default=30, ge=1, le=1440, strict=True)
    cache_gib: int = Field(default=8, ge=1, le=16384, strict=True)
    evidence_gib: int = Field(default=100, ge=1, le=16384, strict=True)
    retention_days: int = Field(default=30, ge=1, le=3650, strict=True)
    max_concurrent_channels: int = Field(default=2, ge=1, le=8, strict=True)
    pause_on_other_recording: bool = Field(default=True, strict=True)


def load(database):
    saved = database.settings.find_one({"_id": "watch_storage"}, {"value": 1}) or {}
    return Storage.model_validate(saved.get("value", {}))


def save(database, storage):
    database.settings.update_one({"_id": "watch_storage"}, {"$set": {
        "key": "watch_storage", "value": storage.model_dump(), "updated_at": datetime.now(UTC),
    }}, upsert=True)


def media_root():
    return Path(os.getenv("WATCH_MEDIA_ROOT", "/data/watch-media")).resolve()


def media_path(root, relative):
    base = Path(root).resolve()
    target = (base / relative).resolve()
    if not target.is_relative_to(base) or target == base:
        raise ValueError("watch media outside its volume")
    return target
