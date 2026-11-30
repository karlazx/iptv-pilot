"""Mongo-backed runtime settings with environment fallbacks.

Saved documents live in ``settings`` under a stable ``key``. Until the first
save, environment variables remain authoritative so existing deployments keep
working without a migration. Secret fields use the push-config pattern: the UI
never echoes them, and an empty submission keeps the stored value.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from typing import Any, Callable


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def env_str(name: str, default: str = "") -> str:
    raw = os.getenv(name)
    return default if raw is None else str(raw)


def clean(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def clamp_int(value: Any, default: int, minimum: int | None = None, maximum: int | None = None) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    if minimum is not None:
        number = max(minimum, number)
    if maximum is not None:
        number = min(maximum, number)
    return number


def clamp_float(value: Any, default: float, minimum: float | None = None, maximum: float | None = None) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    if minimum is not None:
        number = max(minimum, number)
    if maximum is not None:
        number = min(maximum, number)
    return number


def load_document(database, key: str) -> dict[str, Any]:
    settings = getattr(database, "settings", None) if database is not None else None
    if settings is None:
        return {}
    row = settings.find_one({"key": key}) or {}
    stored = row.get("value") or {}
    return stored if isinstance(stored, dict) else {}


def save_document(database, key: str, value: dict[str, Any]) -> None:
    database.settings.update_one(
        {"key": key},
        {"$set": {"value": value, "updated_at": datetime.now(UTC)}},
        upsert=True,
    )


def merge_secrets(
    incoming: dict[str, Any],
    stored: dict[str, Any],
    base: dict[str, Any],
    secret_fields: set[str],
) -> dict[str, Any]:
    """Prefer non-empty incoming secrets, else stored, else env base."""
    merged = dict(base)
    for field, value in incoming.items():
        if field in secret_fields:
            text = clean(value)
            if text:
                merged[field] = text
            elif stored.get(field):
                merged[field] = stored[field]
            continue
        merged[field] = value
    for field in secret_fields:
        if field not in incoming and stored.get(field):
            merged[field] = stored[field]
    return merged


def publicize(config: dict[str, Any], secret_fields: set[str]) -> dict[str, Any]:
    payload = dict(config)
    for field in secret_fields:
        payload[f"has_{field}"] = bool(payload.pop(field, None))
    return payload


def load_section(
    database,
    key: str,
    defaults: Callable[[], dict[str, Any]],
    normalize: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]],
) -> dict[str, Any]:
    base = defaults()
    stored = load_document(database, key)
    if not stored:
        return normalize(base, base)
    return normalize({**base, **stored}, base)


def save_section(
    database,
    key: str,
    payload: dict[str, Any],
    defaults: Callable[[], dict[str, Any]],
    normalize: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]],
    secret_fields: set[str] | None = None,
) -> dict[str, Any]:
    secrets = secret_fields or set()
    base = defaults()
    stored = load_document(database, key)
    merged = merge_secrets(payload, stored, base, secrets)
    settings = normalize(merged, base)
    save_document(database, key, settings)
    return settings
