"""Import M3U / TXT playlists as backup live sources, preferred sources, new channels, or catchup-only templates."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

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
    set_preferred,
    sync_channel_mirror,
)

IMPORT_MODES = {"backup_live", "preferred_live", "catchup_only"}


@dataclass
class ImportRow:
    channel_id: str | None
    channel_name: str | None
    matched_by: str | None
    url: str
    name: str
    action: str  # create | create_channel | promote | exists | unbound | update_catchup | no_catchup
    catchup: dict[str, Any] | None = None
    group: str = ""
    raw_channel_id: str = ""

    def as_dict(self, *, include_raw: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "channel_id": self.channel_id,
            "channel_name": self.channel_name,
            "matched_by": self.matched_by,
            "url": self.url if include_raw else redact_stream_url(self.url),
            "name": self.name,
            "action": self.action,
            "has_catchup": self.catchup is not None,
            "group": self.group,
        }
        if include_raw:
            payload["_raw_channel_id"] = self.raw_channel_id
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


def resolve_batch_name(
    *,
    batch_name: str | None = None,
    filename: str | None = None,
    source: str | None = None,
) -> str:
    """Derive a clean, human-readable source batch label."""
    for raw in (batch_name,):
        cleaned = re.sub(r"\s+", " ", (raw or "")).strip()[:60]
        if cleaned:
            return cleaned
    if filename:
        stem = Path(filename).stem.strip()
        stem = re.sub(r"\s+", " ", stem)[:60]
        if stem:
            return stem
    if source:
        src = source.strip()
        if src.startswith(("http://", "https://")):
            parsed = urlparse(src)
            stem = Path(parsed.path).stem if parsed.path else ""
            label = stem or parsed.hostname or "M3U 导入"
            return f"M3U:{label}"[:60]
        stem = Path(src).stem.strip()
        if stem:
            return stem[:60]
    return "M3U 导入"


def source_origin_key(source_id_seed: str) -> str:
    return f"m3u-import:{hashlib.sha256(source_id_seed.encode()).hexdigest()[:16]}"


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


def _derive_new_channel_id(entry: M3UEntry) -> str:
    raw = (entry.channel_id or entry.name or "").strip()
    cleaned = re.sub(r"[\r\n\t]+", " ", raw).strip()[:100]
    return cleaned or f"CH-{hashlib.sha256(entry.url.encode()).hexdigest()[:8]}"


def _load_import_text(*, source: str | None, content: str | None) -> tuple[str, str]:
    if content is not None and content.strip():
        return content, f"content:{hashlib.sha256(content.encode('utf-8', errors='replace')).hexdigest()[:16]}"
    if source and source.strip():
        return read_source(source.strip()), source.strip()
    raise ValueError("请上传本地 M3U/TXT 文件、粘贴列表内容，或填写有效的 HTTP(S) 订阅地址")


def _preview_internal(
    database,
    *,
    source: str | None = None,
    content: str | None = None,
    filename: str | None = None,
    batch_name: str | None = None,
    match: tuple[str, ...] = ("tvg_id", "name", "normalized_name"),
    import_mode: str = "backup_live",
    create_missing_channels: bool = False,
    limit: int = 1000,
    include_raw: bool = False,
) -> dict[str, Any]:
    if import_mode not in IMPORT_MODES:
        raise ValueError(f"不支持的导入模式：{import_mode}")
    text, key_seed = _load_import_text(source=source, content=content)
    entries = parse_m3u_text(text)
    if not entries:
        raise ValueError("未解析到任何有效 HTTP(S) 直播或回放线路，请检查文件内容是否为标准 M3U 或 TXT 格式")

    resolved_batch = resolve_batch_name(batch_name=batch_name, filename=filename, source=source)
    channels = list(
        database.channels.find(
            {},
            {"channel_id": 1, "name": 1, "name_override": 1, "catchup": 1, "preferred_source_id": 1},
        )
    )
    channel_names = {row["channel_id"]: row.get("name_override") or row.get("name") for row in channels}
    channel_catchup = {row["channel_id"]: row.get("catchup") for row in channels}
    channel_preferred = {row["channel_id"]: row.get("preferred_source_id") for row in channels}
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
                        group=entry.group,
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
                    group=entry.group,
                )
            )
            continue

        # backup_live / preferred_live mode
        target_cid = channel_id
        raw_cid = _derive_new_channel_id(entry)
        key = (target_cid or f"new:{raw_cid}", url_key(entry.url))
        if key in seen:
            continue
        seen.add(key)

        if target_cid is None:
            if create_missing_channels:
                action = "create_channel"
            else:
                action = "unbound"
        else:
            existing_src = duplicate_url(database, target_cid, entry.url)
            if existing_src:
                if import_mode == "preferred_live" and existing_src.get("source_id") != channel_preferred.get(target_cid):
                    action = "promote"
                else:
                    action = "exists"
            else:
                action = "create"

        rows.append(
            ImportRow(
                channel_id=target_cid,
                channel_name=channel_names.get(target_cid) if target_cid else entry.name,
                matched_by=result.matched_by or ("auto_create" if action == "create_channel" else None),
                url=entry.url,
                name=entry.name,
                action=action,
                catchup=catchup_cfg,
                group=entry.group,
                raw_channel_id=raw_cid,
            )
        )

    counts = {
        "total": len(rows),
        "create": sum(1 for row in rows if row.action == "create"),
        "create_channel": sum(1 for row in rows if row.action == "create_channel"),
        "promote": sum(1 for row in rows if row.action == "promote"),
        "update_catchup": sum(1 for row in rows if row.action == "update_catchup"),
        "exists": sum(1 for row in rows if row.action == "exists"),
        "unbound": sum(1 for row in rows if row.action == "unbound"),
        "no_catchup": sum(1 for row in rows if row.action == "no_catchup"),
    }
    return {
        "import_mode": import_mode,
        "batch_name": resolved_batch,
        "create_missing_channels": create_missing_channels,
        "rows": [row.as_dict(include_raw=include_raw) for row in rows[:limit]],
        "truncated": len(rows) > limit,
        "counts": counts,
        "origin_key": source_origin_key(f"{resolved_batch}:{key_seed}"),
    }


def preview_import(
    database,
    *,
    source: str | None = None,
    content: str | None = None,
    filename: str | None = None,
    batch_name: str | None = None,
    match: tuple[str, ...] = ("tvg_id", "name", "normalized_name"),
    import_mode: str = "backup_live",
    create_missing_channels: bool = False,
    limit: int = 1000,
) -> dict[str, Any]:
    return _preview_internal(
        database,
        source=source,
        content=content,
        filename=filename,
        batch_name=batch_name,
        match=match,
        import_mode=import_mode,
        create_missing_channels=create_missing_channels,
        limit=limit,
        include_raw=False,
    )


def apply_import(
    database,
    *,
    source: str | None = None,
    content: str | None = None,
    filename: str | None = None,
    batch_name: str | None = None,
    match: tuple[str, ...] = ("tvg_id", "name", "normalized_name"),
    import_mode: str = "backup_live",
    create_missing_channels: bool = False,
) -> dict[str, Any]:
    preview = _preview_internal(
        database,
        source=source,
        content=content,
        filename=filename,
        batch_name=batch_name,
        match=match,
        import_mode=import_mode,
        create_missing_channels=create_missing_channels,
        limit=10000,
        include_raw=True,
    )
    origin_key = preview["origin_key"]
    resolved_batch = preview["batch_name"]
    now = datetime.now(UTC)

    if import_mode == "catchup_only":
        updated = 0
        for row in preview["rows"]:
            if row["action"] != "update_catchup" or not row.get("channel_id"):
                continue
            catchup_doc = dict(row["_catchup_raw"])
            catchup_doc["batch_name"] = resolved_batch
            catchup_doc["auth_updated_at"] = now
            database.channels.update_one(
                {"channel_id": row["channel_id"]},
                {"$set": {"catchup": catchup_doc, "updated_at": now}},
            )
            updated += 1
        return {
            "import_mode": import_mode,
            "batch_name": resolved_batch,
            "created": 0,
            "channels_created": 0,
            "promoted": 0,
            "disabled": 0,
            "catchup_updated": updated,
            "counts": preview["counts"],
            "origin_key": origin_key,
        }

    # backup_live / preferred_live mode
    created = 0
    channels_created = 0
    promoted = 0
    catchup_bound = 0
    touched_channels: set[str] = set()
    preferred_set_channels: set[str] = set()

    for row in preview["rows"]:
        channel_id = row["channel_id"]
        action = row["action"]

        if action == "create_channel":
            new_cid = row.get("_raw_channel_id") or row["name"]
            existing_ch = database.channels.find_one({"channel_id": new_cid})
            if not existing_ch:
                database.channels.insert_one(
                    {
                        "channel_id": new_cid,
                        "name": row["name"] or new_cid,
                        "m3u_url": row["url"],
                        "enabled": True,
                        "source": "import",
                        "source_policy": "locked_primary",
                        "raw_m3u": {"group-title": row.get("group") or ""},
                        "stream_candidates": [row["url"]],
                        "created_at": now,
                        "updated_at": now,
                    }
                )
                channels_created += 1
            channel_id = new_cid

        if not channel_id:
            continue

        touched_channels.add(channel_id)
        created_doc = None
        if action in {"create", "create_channel"}:
            if not duplicate_url(database, channel_id, row["url"]):
                created_doc = create_source(
                    database,
                    channel_id=channel_id,
                    url=row["url"],
                    label=row["name"] or redact_stream_url(row["url"]),
                    kind="backup_m3u",
                    provider=resolved_batch,
                    origin="import",
                    origin_key=f"{origin_key}:{row['name'][:80]}",
                    priority=next_priority(database, channel_id),
                )
                created += 1
            else:
                created_doc = duplicate_url(database, channel_id, row["url"])
        elif action == "promote":
            created_doc = duplicate_url(database, channel_id, row["url"])

        # Promote to locked preferred if requested or if this is a brand-new channel's first source.
        should_promote = (
            (import_mode == "preferred_live" or action == "create_channel")
            and created_doc is not None
            and channel_id not in preferred_set_channels
        )
        if should_promote:
            set_preferred(database, channel_id, created_doc["source_id"])
            preferred_set_channels.add(channel_id)
            promoted += 1

        if row.get("_catchup_raw"):
            existing = database.channels.find_one({"channel_id": channel_id}, {"catchup": 1}) or {}
            if not (existing.get("catchup") or {}).get("source_template"):
                catchup_doc = dict(row["_catchup_raw"])
                catchup_doc["batch_name"] = resolved_batch
                catchup_doc["auth_updated_at"] = now
                database.channels.update_one(
                    {"channel_id": channel_id},
                    {"$set": {"catchup": catchup_doc, "updated_at": now}},
                )
                catchup_bound += 1

    # Only disable disappeared entries from the SAME batch (never touch other import batches!).
    disabled = 0
    if source:
        imported = list(
            database.sources.find(
                {
                    "origin": "import",
                    "provider": resolved_batch,
                }
            )
        )
        present = {url_key(row["url"]) for row in preview["rows"]}
        for source_row in imported:
            if source_row.get("url_key") in present or not source_row.get("enabled", True):
                continue
            database.sources.update_one(
                {"source_id": source_row["source_id"]},
                {"$set": {"enabled": False, "missing_from_seed": True}},
            )
            disabled += 1
            if source_row.get("channel_id"):
                touched_channels.add(source_row["channel_id"])

    for channel_id in touched_channels:
        sync_channel_mirror(database, database.channels.find_one({"channel_id": channel_id}))

    return {
        "import_mode": import_mode,
        "batch_name": resolved_batch,
        "created": created,
        "channels_created": channels_created,
        "promoted": promoted,
        "disabled": disabled,
        "catchup_updated": catchup_bound,
        "counts": preview["counts"],
        "origin_key": origin_key,
    }
