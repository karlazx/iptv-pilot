from __future__ import annotations

import gzip
import io
import logging
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import get_ident
from xml.etree import ElementTree

import httpx
from pymongo import UpdateOne

from iptv_pilot.common.db import configure_logging, connect_database, run_forever
from iptv_pilot.settings import load_epg

logger = logging.getLogger(__name__)


class InvalidGuide(ValueError):
    """Only fixed, public failure categories may be used here."""


def parse_xmltv_time(value: str) -> datetime:
    cleaned = value.strip()
    match = re.match(r"^(\d{14})(?:\s*([+-]\d{4}))?", cleaned)
    if not match:
        raise InvalidGuide("timestamp")
    compact, offset = match.groups()
    try:
        parsed = datetime.strptime(compact + (offset or "+0000"), "%Y%m%d%H%M%S%z")
        return parsed.astimezone(UTC)
    except (ValueError, OverflowError):
        raise InvalidGuide("timestamp") from None


def decode_payload(payload: bytes, url: str) -> bytes:
    if payload.startswith(b"\x1f\x8b") or url.endswith(".gz"):
        return gzip.decompress(payload)
    return payload


def _required(element, name):
    value = element.get(name)
    if not value or not value.strip():
        raise InvalidGuide("missing_field")
    return value


def iter_xmltv(payload: bytes):
    try:
        events = ElementTree.iterparse(io.BytesIO(payload), events=("start", "end"))
        _, root = next(events)
        if root.tag != "tv":
            raise InvalidGuide("root")
        depth = 0
        for event, element in events:
            if event == "start":
                depth += 1
                continue
            depth -= 1
            if depth != 0:
                continue
            # Detach each complete child; clear() alone leaves a growing root.
            root.remove(element)
            if element.tag == "channel":
                channel_id = _required(element, "id")
                yield "channel", {
                    "channel_id": channel_id,
                    "name": (element.findtext("display-name") or channel_id).strip(),
                    "epg_source": "xmltv",
                    "updated_at": datetime.now(UTC),
                }
            elif element.tag == "programme":
                start = parse_xmltv_time(_required(element, "start"))
                end = parse_xmltv_time(_required(element, "stop"))
                yield "programme", {
                    "channel_id": _required(element, "channel"),
                    "start_time": start,
                    "end_time": end,
                    "title": (element.findtext("title") or "未命名节目").strip(),
                    "description": (element.findtext("desc") or "").strip(),
                    "raw": {
                        "category": [node.text for node in element.findall("category") if node.text],
                        "source_attrs": dict(element.attrib),
                    },
                }
    except InvalidGuide:
        raise
    except (ElementTree.ParseError, LookupError, ValueError, StopIteration):
        raise InvalidGuide("xml") from None


def fetch_source(url: str, timeout: float) -> bytes:
    """Fetch one source and keep signed URLs out of HTTPX request logs."""
    try:
        if url.startswith(("file://", "/")):
            return decode_payload(Path(url.removeprefix("file://")).read_bytes(), url)
        http_logger = logging.getLogger("httpx")
        thread = get_ident()

        def other_thread(record):
            return record.thread != thread

        http_logger.addFilter(other_thread)
        try:
            with httpx.Client(timeout=timeout, follow_redirects=True) as client:
                response = client.get(url)
                response.raise_for_status()
                return decode_payload(response.content, url)
        finally:
            http_logger.removeFilter(other_thread)
    except Exception:
        raise InvalidGuide("fetch") from None


def _indexed_sources(database):
    """Keep the configured position even when an earlier download failed."""
    from iptv_pilot.settings.catalog import apply_outbound_proxy

    apply_outbound_proxy(database)
    epg = load_epg(database)
    urls = [value.strip() for value in epg["urls"].split(",") if value.strip()]
    timeout = float(epg["request_timeout"])
    if not urls:
        raise RuntimeError("EPG_URLS is empty")
    for index, url in enumerate(urls, 1):
        try:
            payload = fetch_source(url, timeout)
        except Exception:
            logger.warning("EPG source %d failed category=fetch", index)
            continue
        yield index, url, payload


def fetch_epg_sources(database=None) -> list[tuple[str, bytes]]:
    payloads = [(url, payload) for _, url, payload in _indexed_sources(database)]
    if not payloads:
        raise RuntimeError("all EPG sources failed")
    return payloads


def fetch_epg(database=None) -> tuple[str, bytes]:
    """Return the first usable source; retained for callers and tests."""
    source, payload = fetch_epg_sources(database)[0]
    return source, payload


def ingest_once(database) -> None:
    valid = 0
    channel_ops: list[UpdateOne] = []
    programme_ops: list[UpdateOne] = []
    channels = programmes = 0
    # Earlier sources win on duplicate (channel, start) pairs, so list them in
    # priority order and let the first writer own each programme.
    seen_programmes: set[tuple[str, datetime]] = set()
    seen_channels: set[str] = set()
    for index, _, payload in _indexed_sources(database):
        # Reach EOF before claiming keys or flushing any batch for this source.
        try:
            if not sum(1 for _ in iter_xmltv(payload)):
                raise InvalidGuide("empty")
        except InvalidGuide as exc:
            logger.warning("EPG source %d failed category=%s", index, exc)
            continue

        valid += 1
        source_channels = source_programmes = 0
        for kind, document in iter_xmltv(payload):
            if kind == "channel":
                key = document["channel_id"]
                if key in seen_channels:
                    continue
                seen_channels.add(key)
                channel_ops.append(
                    UpdateOne(
                        {"channel_id": key},
                        {
                            "$set": document,
                            "$setOnInsert": {"created_at": datetime.now(UTC), "enabled": False},
                        },
                        upsert=True,
                    )
                )
                channels += 1
                source_channels += 1
            else:
                key = (document["channel_id"], document["start_time"])
                if key in seen_programmes:
                    continue
                seen_programmes.add(key)
                programme_ops.append(
                    UpdateOne(
                        {"channel_id": document["channel_id"], "start_time": document["start_time"]},
                        {"$set": document},
                        upsert=True,
                    )
                )
                programmes += 1
                source_programmes += 1
            if len(channel_ops) >= 500:
                database.channels.bulk_write(channel_ops, ordered=False)
                channel_ops = []
            if len(programme_ops) >= 1000:
                database.epg_programs.bulk_write(programme_ops, ordered=False)
                programme_ops = []
        logger.info(
            "EPG source ingested source=%s channels=%s programmes=%s",
            index,
            source_channels,
            source_programmes,
        )
    if not valid:
        raise RuntimeError("all EPG sources failed")
    if channel_ops:
        database.channels.bulk_write(channel_ops, ordered=False)
    if programme_ops:
        database.epg_programs.bulk_write(programme_ops, ordered=False)
    disabled = database.channels.update_many(
        {"epg_source": "xmltv", "m3u_url": {"$exists": False}},
        {"$set": {"enabled": False}},
    )
    coverage = upcoming_coverage(database)
    logger.info(
        "EPG ingest complete sources=%s channels=%s programmes=%s epg_only_disabled=%s "
        "upcoming_24h=%s",
        valid,
        channels,
        programmes,
        disabled.modified_count,
        coverage,
    )
    if coverage == 0:
        logger.error("EPG ingest produced no programmes in the next 24 hours")


def upcoming_coverage(database, hours: int = 24) -> int:
    now = datetime.now(UTC)
    return database.epg_programs.count_documents(
        {"start_time": {"$gte": now, "$lte": now + timedelta(hours=hours)}}
    )


def main() -> None:
    configure_logging()
    database = connect_database()
    run_forever(
        lambda: ingest_once(database),
        lambda: max(60, int(load_epg(database)["refresh_minutes"]) * 60),
    )


if __name__ == "__main__":
    main()
