"""Import an M3U list as backup live sources or catchup-only templates without touching primary sources."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from iptv_pilot.sources.catchup import (
    extract_catchup_from_m3u_entry,
    redact_stream_url,
)
from iptv_pilot.sources.m3u import M3UEntry, match_entries, parse_m3u_text, read_source
from iptv_pilot.sources.models import url_key
from iptv_pilot.sources.store import (
    create_source,
    duplicate_url,
    next_priority,
    sync_channel_mirror,
)

IMPORT_MODES = {"backup_live", "catchup_only"}


@dataclass
class ImportRow:
    channel_id: str | None
    channel_name: str | None
    matched_by: str | None
    url: str
    name: str
    action: str  # create | exists | unbound | update_catchup | no_catchup
    catchup: dict[str, Any] | None = None

    def as_dict(self, *, include_raw: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "channel_id": self.channel_id,
            "channel_name": self.channel_name,
            "matched_by": self.matched_by,
            "url": self.url if include_raw else redact_stream_url(self.url),
            "name": self.name,
            "action": self.action,
            "has_catchup": self.catchup is not None,
        }
        if self.catchup is not None:
            payload["catchup_mode"] = self.catchup.get("mode")
            payload["catchup_days"] = self.catchup.get("days")
            payload["catchup_source"] = (
                self.catchup.get("source_template")
                if include_raw
                else redact_stream_url(self.catchup.get("source_template"))
            )
            if include_raw:
                payload["_catchup_raw"] = self.catchup
        return payload


def source_origin_key(source_url: str) -> str:
    return f"m3u-import:{hashlib.sha256(source_url.encode()).hexdigest()[:16]}"


def _catchup_same(existing: dict[str, Any] | None, incoming: dict[str, Any]) -> bool:
    if not isinstance(existing, dict):
        return False
    return (
        existing.get("mode") == incoming.get("mode")
        and existing.get("source_template") == incoming.get("source_template")
        and existing.get("base_url") == incoming.get("base_url")
        and int(existing.get("days") or 7) == int(incoming.get("days") or 7)
        and existing.get("timezone") == incoming.get("timezone")
        and bool(existing.get("enabled")) is True
    )


def _preview_internal(
    database,
    *,
    source: str,
    match: tuple[str, ...] = ("tvg_id", "name", "normalized_name"),
    import_mode: str = "backup_live",
    limit: int = 1000,
    include_raw: bool = False,
) -> dict[str, Any]:
    if import_mode not in IMPORT_MODES:
        raise ValueError(f"不支持的导入模式：{import_mode}")
    text = read_source(source)
    entries = parse_m3u_text(text)
    channels = list(
        database.channels.find(
            {},
            {"channel_id": 1, "name": 1, "name_override": 1, "catchup": 1},
        )
    )
    channel_names = {row["channel_id"]: row.get("name_override") or row.get("name") for row in channels}
    channel_catchup = {row["channel_id"]: row.get("catchup") for row in channels}
    results = match_entries(entries, channels, by=match)
    rows: list[ImportRow] = []
    seen: set[tuple[str | None, str]] = set()
    seen_catchup_channels: set[str] = set()

    for result in results:
        entry: M3UEntry = result.entry
        channel_id = result.channel_id
        catchup_cfg = extract_catchup_from_m3u_entry(entry)

        if import_mode == "catchup_only":
            if catchup_cfg is None:
                key = (channel_id, f"nocatchup:{url_key(entry.url)}")
                if key in seen:
                    continue
                seen.add(key)
                rows.append(
                    ImportRow(
                        channel_id=channel_id,
                        channel_name=channel_names.get(channel_id) if channel_id else None,
                        matched_by=result.matched_by,
                        url=entry.url,
                        name=entry.name,
                        action="no_catchup",
                        catchup=None,
                    )
                )
                continue
            if channel_id is None:
                key = (None, url_key(catchup_cfg.get("source_template") or entry.url))
                if key in seen:
                    continue
                seen.add(key)
                action = "unbound"
            else:
                if channel_id in seen_catchup_channels:
                    continue
                seen_catchup_channels.add(channel_id)
                action = "exists" if _catchup_same(channel_catchup.get(channel_id), catchup_cfg) else "update_catchup"
            rows.append(
                ImportRow(
                    channel_id=channel_id,
                    channel_name=channel_names.get(channel_id) if channel_id else None,
                    matched_by=result.matched_by,
                    url=entry.url,
                    name=entry.name,
                    action=action,
                    catchup=catchup_cfg,
                )
            )
            continue

        # backup_live mode
        key = (channel_id, url_key(entry.url))
        if key in seen:
            continue
        seen.add(key)
        if channel_id is None:
            action = "unbound"
        elif duplicate_url(database, channel_id, entry.url):
            action = "exists"
        else:
            action = "create"
        rows.append(
            ImportRow(
                channel_id=channel_id,
                channel_name=channel_names.get(channel_id) if channel_id else None,
                matched_by=result.matched_by,
                url=entry.url,
                name=entry.name,
                action=action,
                catchup=catchup_cfg,
            )
        )

    counts = {
        "total": len(rows),
        "create": sum(1 for row in rows if row.action == "create"),
        "update_catchup": sum(1 for row in rows if row.action == "update_catchup"),
        "exists": sum(1 for row in rows if row.action == "exists"),
        "unbound": sum(1 for row in rows if row.action == "unbound"),
        "no_catchup": sum(1 for row in rows if row.action == "no_catchup"),
    }
    return {
        "import_mode": import_mode,
        "rows": [row.as_dict(include_raw=include_raw) for row in rows[:limit]],
        "truncated": len(rows) > limit,
        "counts": counts,
        "origin_key": source_origin_key(source),
    }


def preview_import(
    database,
    *,
    source: str,
    match: tuple[str, ...] = ("tvg_id", "name", "normalized_name"),
    import_mode: str = "backup_live",
    limit: int = 1000,
) -> dict[str, Any]:
    return _preview_internal(
        database,
        source=source,
        match=match,
        import_mode=import_mode,
        limit=limit,
        include_raw=False,
    )


def apply_import(
    database,
    *,
    source: str,
    match: tuple[str, ...] = ("tvg_id", "name", "normalized_name"),
    import_mode: str = "backup_live",
) -> dict[str, Any]:
    preview = _preview_internal(
        database,
        source=source,
        match=match,
        import_mode=import_mode,
        limit=10000,
        include_raw=True,
    )
    origin_key = preview["origin_key"]
    now = datetime.now(UTC)

    if import_mode == "catchup_only":
        updated = 0
        for row in preview["rows"]:
            if row["action"] != "update_catchup" or not row.get("channel_id"):
                continue
            catchup_doc = dict(row["_catchup_raw"])
            catchup_doc["auth_updated_at"] = now
            database.channels.update_one(
                {"channel_id": row["channel_id"]},
                {"$set": {"catchup": catchup_doc, "updated_at": now}},
            )
            updated += 1
        return {
            "import_mode": import_mode,
            "created": 0,
            "disabled": 0,
            "catchup_updated": updated,
            "counts": preview["counts"],
            "origin_key": origin_key,
        }

    # backup_live mode
    created = 0
    catchup_bound = 0
    for row in preview["rows"]:
        channel_id = row["channel_id"]
        if row["action"] == "create" and channel_id:
            create_source(
                database,
                channel_id=channel_id,
                url=row["url"],
                label=row["name"] or redact_stream_url(row["url"]),
                kind="backup_m3u",
                provider="M3U 导入",
                origin="import",
                origin_key=f"{origin_key}:{row['name'][:80]}",
                priority=next_priority(database, channel_id),
            )
            created += 1
        if channel_id and row.get("_catchup_raw"):
            existing = database.channels.find_one({"channel_id": channel_id}, {"catchup": 1}) or {}
            if not (existing.get("catchup") or {}).get("source_template"):
                catchup_doc = dict(row["_catchup_raw"])
                catchup_doc["auth_updated_at"] = now
                database.channels.update_one(
                    {"channel_id": channel_id},
                    {"$set": {"catchup": catchup_doc, "updated_at": now}},
                )
                catchup_bound += 1

    # Sources from an earlier import of the same list that disappeared are
    # disabled, never deleted, so the user can still see what changed.
    imported = list(database.sources.find({"origin": "import"}))
    present = {url_key(row["url"]) for row in preview["rows"]}
    disabled = 0
    for source_row in imported:
        if source_row.get("url_key") in present or not source_row.get("enabled", True):
            continue
        database.sources.update_one(
            {"source_id": source_row["source_id"]},
            {"$set": {"enabled": False, "missing_from_seed": True}},
        )
        disabled += 1
    for channel_id in {row["channel_id"] for row in preview["rows"] if row["channel_id"]}:
        sync_channel_mirror(database, database.channels.find_one({"channel_id": channel_id}))
    return {
        "import_mode": import_mode,
        "created": created,
        "disabled": disabled,
        "catchup_updated": catchup_bound,
        "counts": preview["counts"],
        "origin_key": origin_key,
    }
