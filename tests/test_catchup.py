"""Unit and integration tests for Catchup / TVOD (Iteration 11 / rc.32).

All fixtures use synthetic ``example.invalid`` URLs and a local loopback HTTP
server serving synthetic MPEG-TS packets — zero real streams or credentials.
"""

from __future__ import annotations

import copy
import re
import threading
import time
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

from bson import ObjectId
from fastapi.testclient import TestClient

from iptv_pilot.recorder import catchup as catchup_recorder
from iptv_pilot.recorder import main as recorder_main
from iptv_pilot.scheduler.planning import build_plan
from iptv_pilot.scheduler.rules import resolve_windows
from iptv_pilot.settings import load_catchup, save_catchup
from iptv_pilot.sources import store
from iptv_pilot.sources.catchup import (
    extract_catchup_from_m3u_entry,
    public_catchup,
    redact_stream_url,
    redact_urls_in_text,
    refresh_catchup_auth,
    render_catchup_url,
)
from iptv_pilot.sources.importing import apply_import, preview_import
from iptv_pilot.sources.m3u import parse_m3u_text
from iptv_pilot.web import main as web_main

# ---------------------------------------------------------------------------
# Minimal in-memory Mongo-compatible fake DB (zero extra test dependencies)
# ---------------------------------------------------------------------------


def _get_dotted(doc: dict, key: str):
    cur = doc
    for part in key.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _MISSING
    return cur


def _set_dotted(doc: dict, key: str, value) -> None:
    parts = key.split(".")
    cur = doc
    for part in parts[:-1]:
        if not isinstance(cur.get(part), dict):
            cur[part] = {}
        cur = cur[part]
    cur[parts[-1]] = copy.deepcopy(value)


def _unset_dotted(doc: dict, key: str) -> None:
    parts = key.split(".")
    cur = doc
    for part in parts[:-1]:
        if not isinstance(cur, dict) or part not in cur:
            return
        cur = cur[part]
    if isinstance(cur, dict):
        cur.pop(parts[-1], None)


_MISSING = object()


def _eval_expr(doc: dict, expr):
    if isinstance(expr, str) and expr.startswith("$"):
        val = _get_dotted(doc, expr[1:])
        return None if val is _MISSING else val
    if not isinstance(expr, dict):
        return expr
    if "$ifNull" in expr:
        for item in expr["$ifNull"]:
            val = _eval_expr(doc, item)
            if val is not None:
                return val
        return None
    if "$gte" in expr:
        a, b = _eval_expr(doc, expr["$gte"][0]), _eval_expr(doc, expr["$gte"][1])
        return a is not None and b is not None and a >= b
    if "$lt" in expr:
        a, b = _eval_expr(doc, expr["$lt"][0]), _eval_expr(doc, expr["$lt"][1])
        return a is not None and b is not None and a < b
    return False


def _match_doc(doc: dict, query: dict) -> bool:
    for key, expected in (query or {}).items():
        if key == "$and":
            if not all(_match_doc(doc, sub) for sub in expected):
                return False
            continue
        if key == "$or":
            if not any(_match_doc(doc, sub) for sub in expected):
                return False
            continue
        if key == "$expr":
            if not _eval_expr(doc, expected):
                return False
            continue
        actual = _get_dotted(doc, key)
        if isinstance(expected, dict):
            for op, val in expected.items():
                if op == "$ne":
                    if (None if actual is _MISSING else actual) == val:
                        return False
                elif op == "$in":
                    if actual is _MISSING or actual not in val:
                        return False
                elif op == "$nin":
                    if actual is not _MISSING and actual in val:
                        return False
                elif op == "$exists":
                    if bool(actual is not _MISSING) != bool(val):
                        return False
                elif op == "$gte":
                    if actual is _MISSING or actual is None or not (actual >= val):
                        return False
                elif op == "$lte":
                    if actual is _MISSING or actual is None or not (actual <= val):
                        return False
                elif op == "$gt":
                    if actual is _MISSING or actual is None or not (actual > val):
                        return False
                elif op == "$lt":
                    if actual is _MISSING or actual is None or not (actual < val):
                        return False
                elif op == "$regex":
                    flags = re.I if "i" in expected.get("$options", "") else 0
                    if actual is _MISSING or not isinstance(actual, str) or not re.search(val, actual, flags):
                        return False
                elif op == "$options":
                    continue
                elif op == "$type":
                    if val == "date" and not isinstance(actual, datetime):
                        return False
                elif op == "$size":
                    if not isinstance(actual, list) or len(actual) != val:
                        return False
        else:
            if expected is None:
                if actual is not _MISSING and actual is not None:
                    return False
            elif actual is _MISSING or actual != expected:
                return False
    return True


def _apply_update(doc: dict, update: dict) -> None:
    for key, val in (update.get("$set") or {}).items():
        _set_dotted(doc, key, val)
    for key in (update.get("$unset") or {}).keys():
        _unset_dotted(doc, key)
    for key, delta in (update.get("$inc") or {}).items():
        cur = _get_dotted(doc, key)
        _set_dotted(doc, key, (0 if cur is _MISSING or cur is None else cur) + delta)


class _FakeCursor(list):
    def sort(self, field, direction=1):
        if isinstance(field, list):
            specs = field
        else:
            specs = [(field, direction)]
        rows = list(self)
        for f, d in reversed(specs):
            rows.sort(
                key=lambda x: (
                    _get_dotted(x, f) is _MISSING or _get_dotted(x, f) is None,
                    "" if (_get_dotted(x, f) is _MISSING or _get_dotted(x, f) is None) else _get_dotted(x, f),
                ),
                reverse=d < 0,
            )
        return _FakeCursor(rows)

    def limit(self, n: int):
        return _FakeCursor(self[:n])


class _FakeCollection:
    def __init__(self) -> None:
        self.docs: list[dict] = []

    def insert_one(self, doc: dict):
        row = copy.deepcopy(doc)
        row.setdefault("_id", ObjectId())
        self.docs.append(row)
        return SimpleNamespace(inserted_id=row["_id"])

    def insert_many(self, docs: list[dict]):
        ids = [self.insert_one(d).inserted_id for d in docs]
        return SimpleNamespace(inserted_ids=ids)

    def find(self, query=None, projection=None):
        matched = [copy.deepcopy(d) for d in self.docs if _match_doc(d, query or {})]
        return _FakeCursor(matched)

    def find_one(self, query=None, projection=None, sort=None):
        cur = self.find(query)
        if sort:
            cur = cur.sort(sort)
        return cur[0] if cur else None

    def count_documents(self, query=None, limit=None) -> int:
        n = len(self.find(query))
        return min(n, limit) if limit is not None else n

    def distinct(self, field: str, query=None) -> list:
        vals = []
        for doc in self.find(query):
            v = _get_dotted(doc, field)
            if v is not _MISSING and v not in vals:
                vals.append(v)
        return vals

    def update_one(self, query: dict, update: dict, upsert: bool = False):
        doc = next((d for d in self.docs if _match_doc(d, query)), None)
        if doc is None:
            if not upsert:
                return SimpleNamespace(matched_count=0, modified_count=0, upserted_id=None)
            doc = {"_id": ObjectId()}
            for k, v in query.items():
                if not k.startswith("$") and not isinstance(v, dict):
                    _set_dotted(doc, k, v)
            for k, v in (update.get("$setOnInsert") or {}).items():
                _set_dotted(doc, k, v)
            _apply_update(doc, update)
            self.docs.append(doc)
            return SimpleNamespace(matched_count=0, modified_count=1, upserted_id=doc["_id"])
        _apply_update(doc, update)
        return SimpleNamespace(matched_count=1, modified_count=1, upserted_id=None)

    def update_many(self, query: dict, update: dict):
        count = 0
        for doc in self.docs:
            if _match_doc(doc, query):
                _apply_update(doc, update)
                count += 1
        return SimpleNamespace(matched_count=count, modified_count=count)

    def find_one_and_update(self, query: dict, update: dict, sort=None, return_document=None):
        matched = [d for d in self.docs if _match_doc(d, query)]
        if not matched:
            return None
        if sort:
            specs = sort if isinstance(sort, list) else [(sort, 1)]
            for f, d in reversed(specs):
                matched.sort(
                    key=lambda x: (
                        _get_dotted(x, f) is _MISSING or _get_dotted(x, f) is None,
                        "" if (_get_dotted(x, f) is _MISSING or _get_dotted(x, f) is None) else _get_dotted(x, f),
                    ),
                    reverse=d < 0,
                )
        target = matched[0]
        _apply_update(target, update)
        return copy.deepcopy(target)

    def delete_many(self, query: dict):
        before = len(self.docs)
        self.docs = [d for d in self.docs if not _match_doc(d, query)]
        return SimpleNamespace(deleted_count=before - len(self.docs))

    def aggregate(self, pipeline: list[dict]):
        rows = list(self.docs)
        for stage in pipeline:
            if "$group" in stage:
                field = stage["$group"]["_id"].lstrip("$")
                counts: dict = {}
                for r in rows:
                    k = r.get(field)
                    counts[k] = counts.get(k, 0) + 1
                rows = [{"_id": k, "count": v} for k, v in counts.items()]
        return rows


class _FakeDatabase:
    def __init__(self) -> None:
        self._cols: dict[str, _FakeCollection] = {}

    def __getattr__(self, name: str) -> _FakeCollection:
        return self._cols.setdefault(name, _FakeCollection())

    def __getitem__(self, name: str) -> _FakeCollection:
        return self._cols.setdefault(name, _FakeCollection())


def _make_ts_segment(seq: int, packets: int = 4) -> bytes:
    """Create valid synthetic 188-byte MPEG-TS packets tagged with ``seq``."""
    chunks = []
    marker = f"SEG{seq:04d}".encode("ascii")
    for pkt in range(packets):
        header = bytes([0x47, 0x40 if pkt == 0 else 0x00, 0x11, 0x10 | (pkt & 0x0F)])
        body = (marker + bytes([seq & 0xFF, pkt & 0xFF])).ljust(184, b"\xff")
        chunks.append(header + body)
    return b"".join(chunks)


# ---------------------------------------------------------------------------
# Phase 1: M3U Catchup Parsing, Placeholder Rendering, Redaction & Import
# ---------------------------------------------------------------------------


def test_parse_and_render_catchup_timezones_and_modes():
    m3u_text = (
        "#EXTM3U\n"
        '#EXTINF:-1 tvg-id="DEMO-1" catchup="default" catchup-days="7" '
        'catchup-source="http://catchup.example.invalid/live/demo1/index.m3u8'
        '?playseek=${(b)yyyyMMddHHmmss}-${(e)yyyyMMddHHmmss}&accountinfo=SECRET_VAL_1",Demo One\n'
        "http://live.example.invalid/demo1.m3u8\n"
        '#EXTINF:-1 tvg-id="DEMO-2" catchup="append" catchup-days="99" '
        'catchup-source="?starttime={utc:yyyyMMddHHmmss}&endtime={utcend:yyyyMMddHHmmss}&dur={duration}",Demo Two\n'
        "http://catchup.example.invalid/demo2/index.m3u8?token=TOK_2\n"
        '#EXTINF:-1 tvg-id="DEMO-3" catchup="flussonic" catchup-days="3",Demo Three\n'
        "http://flussonic.example.invalid/ch3/index.m3u8\n"
    )
    entries = parse_m3u_text(m3u_text)
    assert len(entries) == 3

    # 2026-04-12 11:00:00 UTC == 2026-04-12 19:00:00 Asia/Shanghai (UTC+8)
    start = datetime(2026, 4, 12, 11, 0, 0, tzinfo=UTC)
    end = datetime(2026, 4, 12, 11, 30, 0, tzinfo=UTC)

    cfg1 = extract_catchup_from_m3u_entry(entries[0])
    assert cfg1 is not None
    assert cfg1["mode"] == "default"
    assert cfg1["days"] == 7
    url1 = render_catchup_url(cfg1, start, end)
    # Local Asia/Shanghai time must be 19:00:00 - 19:30:00 (no 8h UTC bug!)
    assert "playseek=20260412190000-20260412193000" in url1
    assert "accountinfo=SECRET_VAL_1" in url1

    cfg2 = extract_catchup_from_m3u_entry(entries[1])
    assert cfg2 is not None
    assert cfg2["mode"] == "append"
    assert cfg2["days"] == 30  # clamped to max 30
    url2 = render_catchup_url(cfg2, start, end, live_url="http://lan.example.invalid:4022/rtp/239.0.0.1:8000")
    # Uses catchup M3U base_url, NOT the udpxy live_url!
    assert url2.startswith("http://catchup.example.invalid/demo2/index.m3u8?token=TOK_2&")
    assert "starttime=20260412110000&endtime=20260412113000&dur=1800" in url2

    cfg3 = extract_catchup_from_m3u_entry(entries[2])
    assert cfg3 is not None
    assert cfg3["mode"] == "flussonic"
    url3 = render_catchup_url(cfg3, start, end)
    assert f"/archive-{int(start.timestamp())}-1800.m3u8" in url3


def test_redact_stream_url_and_public_catchup():
    raw = (
        "http://catchup.example.invalid/ch1/index.m3u8"
        "?playseek=${(b)yyyyMMddHHmmss}-${(e)yyyyMMddHHmmss}"
        "&accountinfo=SUPER_SECRET_123&Token=ABC999&fmt=ts&sign=SIG456"
    )
    redacted = redact_stream_url(raw)
    assert "SUPER_SECRET_123" not in redacted
    assert "ABC999" not in redacted
    assert "SIG456" not in redacted
    assert "accountinfo=***" in redacted
    assert "Token=***" in redacted
    assert "sign=***" in redacted
    assert "playseek=${(b)yyyyMMddHHmmss}-${(e)yyyyMMddHHmmss}" in redacted
    assert "fmt=ts" in redacted

    # Ordinary URL without secret keys stays untouched
    plain = "http://lan.example.invalid:4022/rtp/239.0.0.1:8000"
    assert redact_stream_url(plain) == plain

    # Inline URL in error text is redacted
    err = redact_urls_in_text(f"upstream failed on {raw} timeout")
    assert "SUPER_SECRET_123" not in err
    assert "accountinfo=***" in err

    pub = public_catchup({"enabled": True, "mode": "default", "source_template": raw, "days": 7})
    assert pub is not None
    assert "SUPER_SECRET_123" not in pub["source_template"]
    assert "accountinfo=***" in pub["source_template"]


def test_catchup_only_import_preserves_primary_live_source_and_refreshes_auth(tmp_path: Path):
    db = _FakeDatabase()
    primary_url = "http://lan.example.invalid:4022/rtp/239.1.1.1:8000"
    db.channels.insert_one(
        {
            "channel_id": "DEMO-1",
            "name": "Demo One",
            "m3u_url": primary_url,
            "enabled": True,
            "source_policy": "locked_primary",
        }
    )
    primary = store.create_source(
        db,
        channel_id="DEMO-1",
        url=primary_url,
        label="Primary Multicast",
        origin="seed",
        locked=True,
        priority=0,
    )
    store.set_preferred(db, "DEMO-1", primary["source_id"])

    m3u_file = tmp_path / "catchup.m3u"
    m3u_file.write_text(
        "#EXTM3U\n"
        '#EXTINF:-1 tvg-id="DEMO-1" catchup="default" catchup-days="7" '
        'catchup-source="http://catchup.example.invalid/d1/index.m3u8'
        '?playseek=${(b)yyyyMMddHHmmss}-${(e)yyyyMMddHHmmss}&accountinfo=OLD_TOKEN%2B1",Demo One\n'
        "http://catchup.example.invalid/d1/live.m3u8?accountinfo=OLD_TOKEN%2B1\n",
        encoding="utf-8",
    )

    preview = preview_import(db, source=str(m3u_file), import_mode="catchup_only")
    assert preview["counts"]["update_catchup"] == 1
    assert "OLD_TOKEN" not in preview["rows"][0]["catchup_source"]
    assert "OLD_TOKEN" not in preview["rows"][0]["url"]

    applied = apply_import(db, source=str(m3u_file), import_mode="catchup_only")
    assert applied["catchup_updated"] == 1
    assert applied["created"] == 0

    ch = db.channels.find_one({"channel_id": "DEMO-1"})
    assert ch["m3u_url"] == primary_url
    assert ch["preferred_source_id"] == primary["source_id"]
    assert ch["source_policy"] == "locked_primary"
    assert db.sources.count_documents({"channel_id": "DEMO-1"}) == 1
    assert ch["catchup"]["enabled"] is True
    assert ch["catchup"]["days"] == 7

    preview2 = preview_import(db, source=str(m3u_file), import_mode="catchup_only")
    assert preview2["counts"]["exists"] == 1
    assert preview2["counts"]["update_catchup"] == 0

    db.channels.update_one(
        {"channel_id": "DEMO-1"},
        {"$set": {"catchup.health": "auth_expired", "catchup.last_error": "HTTP 403"}},
    )
    refreshed = refresh_catchup_auth(
        db,
        sample_url="http://catchup.example.invalid/any/index.m3u8?accountinfo=NEW_TOK%2B99&other=1",
    )
    assert refreshed["updated"] == 1
    assert "accountinfo" in refreshed["param_names"]
    ch_after = db.channels.find_one({"channel_id": "DEMO-1"})
    assert ch_after["catchup"]["health"] == "ok"
    assert ch_after["catchup"]["last_error"] is None
    assert "accountinfo=NEW_TOK%2B99" in ch_after["catchup"]["source_template"]
    assert "${(b)yyyyMMddHHmmss}-${(e)yyyyMMddHHmmss}" in ch_after["catchup"]["source_template"]


# ---------------------------------------------------------------------------
# Phase 2 & 3 Web API: /api/epg, /api/catchup/play, /api/catchup/recordings
# ---------------------------------------------------------------------------


def test_web_catchup_play_epg_enrichment_and_idempotent_recording(monkeypatch):
    db = _FakeDatabase()
    monkeypatch.setattr(web_main, "database", db)

    now = datetime.now(UTC).replace(microsecond=0)
    past_start = now - timedelta(hours=2)
    past_end = now - timedelta(hours=1, minutes=30)
    future_start = now + timedelta(hours=2)
    future_end = now + timedelta(hours=3)
    old_start = now - timedelta(days=10)
    old_end = old_start + timedelta(minutes=30)

    db.channels.insert_one(
        {
            "channel_id": "DEMO-1",
            "name": "Demo One",
            "m3u_url": "http://live.example.invalid/demo1.m3u8",
            "enabled": True,
            "catchup": {
                "enabled": True,
                "mode": "default",
                "source_template": (
                    "http://catchup.example.invalid/demo1/index.m3u8"
                    "?playseek=${(b)yyyyMMddHHmmss}-${(e)yyyyMMddHHmmss}&accountinfo=SECRET_API_TOK"
                ),
                "days": 7,
                "timezone": "Asia/Shanghai",
                "health": "ok",
            },
        }
    )
    db.epg_programs.insert_many(
        [
            {
                "channel_id": "DEMO-1",
                "title": "Evening Tech News",
                "description": "Synthetic news show",
                "start_time": past_start,
                "end_time": past_end,
            },
            {
                "channel_id": "DEMO-1",
                "title": "Future Show",
                "description": "Not started yet",
                "start_time": future_start,
                "end_time": future_end,
            },
        ]
    )

    client = TestClient(web_main.app)

    channels_resp = client.get("/api/channels")
    assert channels_resp.status_code == 200
    ch_json = channels_resp.json()[0]
    assert "SECRET_API_TOK" not in ch_json["catchup"]["source_template"]
    assert "accountinfo=***" in ch_json["catchup"]["source_template"]

    epg_resp = client.get("/api/epg/search", params={"q": "Evening Tech News"})
    assert epg_resp.status_code == 200
    row = epg_resp.json()[0]
    assert row["catchup_available"] is True
    assert row["catchup_days"] == 7
    assert row["recording_id"] is None

    play_ok = client.get(
        "/api/catchup/play",
        params={
            "channel_id": "DEMO-1",
            "start_time": past_start.isoformat(),
            "end_time": past_end.isoformat(),
        },
    )
    assert play_ok.status_code == 200
    play_body = play_ok.json()
    assert play_body["proxy_url"].startswith("/api/live/proxy/")
    assert "SECRET_API_TOK" not in str(play_body)
    token = play_body["proxy_url"].rsplit("/", 1)[-1]
    verified_url = web_main.live_signer.verify(token)
    assert verified_url.startswith("http://catchup.example.invalid/demo1/index.m3u8?playseek=")

    assert (
        client.get(
            "/api/catchup/play",
            params={"channel_id": "DEMO-1", "start_time": future_start.isoformat(), "end_time": future_end.isoformat()},
        ).status_code
        == 422
    )
    assert (
        client.get(
            "/api/catchup/play",
            params={"channel_id": "DEMO-1", "start_time": old_start.isoformat(), "end_time": old_end.isoformat()},
        ).status_code
        == 422
    )
    assert (
        client.get(
            "/api/catchup/play",
            params={
                "channel_id": "DEMO-1",
                "start_time": (now - timedelta(hours=8)).isoformat(),
                "end_time": now.isoformat(),
            },
        ).status_code
        == 422
    )

    rec1 = client.post(
        "/api/catchup/recordings",
        json={
            "channel_id": "DEMO-1",
            "start_time": past_start.isoformat(),
            "end_time": past_end.isoformat(),
            "program_title": "Evening Tech News",
        },
    )
    assert rec1.status_code == 201
    body1 = rec1.json()
    assert body1["capture_mode"] == "catchup"
    assert body1["deduplicated"] is False

    rec2 = client.post(
        "/api/catchup/recordings",
        json={
            "channel_id": "DEMO-1",
            "start_time": past_start.isoformat(),
            "end_time": past_end.isoformat(),
            "program_title": "Evening Tech News",
        },
    )
    assert rec2.status_code == 201
    body2 = rec2.json()
    assert body2["deduplicated"] is True
    assert body2["_id"] == body1["_id"]
    assert db.recordings.count_documents({}) == 1

    epg_resp2 = client.get("/api/epg/search", params={"q": "Evening Tech News"})
    assert epg_resp2.json()[0]["recording_id"] == body1["_id"]
    assert epg_resp2.json()[0]["recording_status"] == "queued"

    status_resp = client.get("/api/system/status")
    assert status_resp.status_code == 200
    cu_status = status_resp.json()["catchup"]
    assert cu_status["channels_enabled"] == 1
    assert cu_status["queued"] == 1

    db.channels.update_one({"channel_id": "DEMO-1"}, {"$set": {"catchup.health": "auth_expired"}})
    assert (
        client.get(
            "/api/catchup/play",
            params={"channel_id": "DEMO-1", "start_time": past_start.isoformat(), "end_time": past_end.isoformat()},
        ).status_code
        == 409
    )


# ---------------------------------------------------------------------------
# Phase 3: Scheduler prefer_catchup, Padding Immunity & Settings
# ---------------------------------------------------------------------------


def test_scheduler_prefer_catchup_live_only_and_no_padding_trim():
    db = _FakeDatabase()
    save_catchup(db, {"enabled": True, "settle_seconds": 120})
    assert load_catchup(db)["settle_seconds"] == 120

    now = datetime(2026, 4, 12, 10, 55, 0, tzinfo=UTC)
    horizon = now + timedelta(minutes=30)

    db.channels.insert_many(
        [
            {
                "channel_id": "DEMO-1",
                "name": "Demo One",
                "m3u_url": "http://live.example.invalid/demo1.m3u8",
                "enabled": True,
                "catchup": {"enabled": True, "mode": "default", "source_template": "http://c.example.invalid/1", "health": "ok"},
            },
            {
                "channel_id": "DEMO-2",
                "name": "Demo Two",
                "m3u_url": "http://live.example.invalid/demo2.m3u8",
                "enabled": True,
                "catchup": {"enabled": True, "mode": "default", "source_template": "http://c.example.invalid/2", "health": "auth_expired"},
            },
        ]
    )
    db.epg_programs.insert_many(
        [
            {
                "channel_id": "DEMO-1",
                "title": "News A",
                "description": "",
                "start_time": datetime(2026, 4, 12, 11, 0, 0, tzinfo=UTC),
                "end_time": datetime(2026, 4, 12, 11, 30, 0, tzinfo=UTC),
            },
            {
                "channel_id": "DEMO-1",
                "title": "News B",
                "description": "",
                "start_time": datetime(2026, 4, 12, 11, 30, 0, tzinfo=UTC),
                "end_time": datetime(2026, 4, 12, 12, 0, 0, tzinfo=UTC),
            },
            {
                "channel_id": "DEMO-2",
                "title": "News C",
                "description": "",
                "start_time": datetime(2026, 4, 12, 11, 0, 0, tzinfo=UTC),
                "end_time": datetime(2026, 4, 12, 11, 30, 0, tzinfo=UTC),
            },
        ]
    )
    db.subscriptions.insert_many(
        [
            {"_id": "sub1", "name": "All News", "match_type": "keyword", "keyword": "News", "enabled": True, "capture_policy": "prefer_catchup"},
            {"_id": "sub2", "name": "Live Only B", "match_type": "keyword", "keyword": "News B", "enabled": True, "capture_policy": "live_only"},
        ]
    )

    due, _queued = build_plan(db, now, horizon)
    by_title = {row["program_title"]: row for row in due}

    assert by_title["News A"]["capture_mode"] == "catchup"
    assert by_title["News A"]["live_asr_enabled"] is False
    assert by_title["News A"]["eligible_at"] == by_title["News A"]["scheduled_end"] + timedelta(seconds=120)

    assert by_title["News C"]["capture_mode"] == "live"
    assert "eligible_at" not in by_title["News C"]

    t0 = datetime(2026, 4, 12, 11, 0, 0, tzinfo=UTC)
    t1 = datetime(2026, 4, 12, 11, 30, 0, tzinfo=UTC)
    t2 = datetime(2026, 4, 12, 12, 0, 0, tzinfo=UTC)
    resolved = resolve_windows(
        [
            {
                "channel_id": "DEMO-1",
                "program_title": "A",
                "capture_mode": "catchup",
                "start_time": t0,
                "end_time": t1,
                "scheduled_start": t0 - timedelta(seconds=60),
                "scheduled_end": t1 + timedelta(seconds=180),
                "status": "queued",
            },
            {
                "channel_id": "DEMO-1",
                "program_title": "B",
                "capture_mode": "catchup",
                "start_time": t1,
                "end_time": t2,
                "scheduled_start": t1 - timedelta(seconds=60),
                "scheduled_end": t2 + timedelta(seconds=180),
                "status": "queued",
            },
        ]
    )
    assert all(not r["padding_trimmed"] for r in resolved)
    assert resolved[0]["scheduled_end"] == t1 + timedelta(seconds=180)
    assert resolved[1]["scheduled_start"] == t1 - timedelta(seconds=60)


# ---------------------------------------------------------------------------
# Phase 3: Pure-Python Bounded Sliding-Window Downloader & Isolation
# ---------------------------------------------------------------------------


def test_sliding_window_catchup_downloader_retry_ordering_and_isolation(tmp_path: Path):
    total_segments = 24
    segment_bytes = [_make_ts_segment(i) for i in range(total_segments)]
    state = {"flaky_hits": 0, "auth_fail": False}

    class SyntheticHlsHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            if state["auth_fail"]:
                self.send_response(403)
                self.end_headers()
                return
            if self.path.startswith("/master.m3u8"):
                body = (
                    "#EXTM3U\n"
                    "#EXT-X-STREAM-INF:BANDWIDTH=1500000\n"
                    "low.m3u8\n"
                    "#EXT-X-STREAM-INF:BANDWIDTH=5000000\n"
                    "high.m3u8\n"
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.apple.mpegurl")
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path.startswith("/high.m3u8"):
                lines = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-TARGETDURATION:10", "#EXT-X-MEDIA-SEQUENCE:0"]
                for i in range(total_segments):
                    lines.append("#EXTINF:10.0,")
                    lines.append(f"seg_{i:03d}.ts")
                lines.append("#EXT-X-ENDLIST")
                body = ("\n".join(lines) + "\n").encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.apple.mpegurl")
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path.startswith("/seg_"):
                idx = int(self.path.split("_")[1].split(".")[0])
                if idx == 0:
                    time.sleep(0.05)
                if idx == 5 and state["flaky_hits"] == 0:
                    state["flaky_hits"] += 1
                    self.send_response(500)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "video/mp2t")
                self.end_headers()
                self.wfile.write(segment_bytes[idx])
                return
            self.send_response(404)
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), SyntheticHlsHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        db = _FakeDatabase()
        now = datetime.now(UTC)
        past_start = now - timedelta(hours=1)
        past_end = now - timedelta(minutes=30)

        db.channels.insert_one(
            {
                "channel_id": "DEMO-1",
                "name": "Demo One",
                "m3u_url": "http://live.example.invalid/demo1.m3u8",
                "enabled": True,
                "catchup": {
                    "enabled": True,
                    "mode": "default",
                    "source_template": f"http://127.0.0.1:{port}/master.m3u8?playseek=${{(b)yyyyMMddHHmmss}}-${{(e)yyyyMMddHHmmss}}&token=SYNTH_TOK",
                    "days": 7,
                    "timezone": "Asia/Shanghai",
                    "health": "ok",
                },
            }
        )
        rec_id = db.recordings.insert_one(
            {
                "channel_id": "DEMO-1",
                "program_title": "Synthetic Catchup Show",
                "start_time": past_start,
                "end_time": past_end,
                "scheduled_start": past_start,
                "scheduled_end": past_end,
                "capture_mode": "catchup",
                "eligible_at": now - timedelta(seconds=10),
                "status": "queued",
                "retry_count": 0,
            }
        ).inserted_id

        # Live recorder must NOT claim or window_expired-fail catchup tasks!
        recorder_main.sweep_stale(db)
        assert db.recordings.find_one({"_id": rec_id})["status"] == "queued"
        assert recorder_main.claim_recording(db, "live-worker") is None

        claimed = catchup_recorder.run_catchup_once(
            db,
            worker_id="catchup-test",
            recording_root=tmp_path,
            retry_base_delay=0.01,
        )
        assert claimed is True
        assert state["flaky_hits"] == 1

        rec = db.recordings.find_one({"_id": rec_id})
        assert rec["status"] == "completed"
        assert rec["capture_method"] == "catchup_http"
        assert rec["catchup_stats"]["segments_ok"] == total_segments
        assert rec["catchup_stats"]["coverage_ratio"] == 1.0
        out_path = Path(rec["file_path"])
        assert out_path.is_file()
        assert not out_path.with_name(out_path.name + ".part").exists()
        assert out_path.read_bytes() == b"".join(segment_bytes)

        # Simulate 403 auth_expired + future queued catchup fallback to live + alert cooldown
        state["auth_fail"] = True
        future_id = db.recordings.insert_one(
            {
                "channel_id": "DEMO-1",
                "program_title": "Upcoming Show",
                "start_time": now + timedelta(minutes=10),
                "end_time": now + timedelta(minutes=40),
                "scheduled_start": now + timedelta(minutes=9),
                "scheduled_end": now + timedelta(minutes=43),
                "capture_mode": "catchup",
                "eligible_at": now + timedelta(minutes=45),
                "status": "queued",
                "retry_count": 0,
            }
        ).inserted_id
        expired_id = db.recordings.insert_one(
            {
                "channel_id": "DEMO-1",
                "program_title": "Expired Auth Show",
                "start_time": past_start - timedelta(hours=1),
                "end_time": past_end - timedelta(hours=1),
                "scheduled_start": past_start - timedelta(hours=1),
                "scheduled_end": past_end - timedelta(hours=1),
                "capture_mode": "catchup",
                "eligible_at": now - timedelta(seconds=5),
                "status": "queued",
                "retry_count": 0,
            }
        ).inserted_id

        assert catchup_recorder.run_catchup_once(db, recording_root=tmp_path, retry_base_delay=0.01) is True

        ch_after = db.channels.find_one({"channel_id": "DEMO-1"})
        assert ch_after["catchup"]["health"] == "auth_expired"
        assert ch_after["catchup"]["auth_alert_until"] is not None

        expired_doc = db.recordings.find_one({"_id": expired_id})
        assert expired_doc["status"] == "failed"
        assert expired_doc["skip_reason"] == "catchup_auth_expired"

        future_doc = db.recordings.find_one({"_id": future_id})
        assert future_doc["capture_mode"] == "live"
        assert future_doc["catchup_fallback_reason"] == "auth_expired"
        assert "eligible_at" not in future_doc

        res2 = catchup_recorder.handle_catchup_auth_expired(db, "DEMO-1", "HTTP 403 again")
        assert res2["alert_triggered"] is False
    finally:
        server.shutdown()
        server.server_close()


def test_ssrf_host_guard_masked_update_and_failed_recording_retry(monkeypatch):
    db = _FakeDatabase()
    monkeypatch.setattr(web_main, "database", db)
    now = datetime.now(UTC).replace(microsecond=0)
    past_start = now - timedelta(hours=1)
    past_end = now - timedelta(minutes=30)

    db.channels.insert_one(
        {
            "channel_id": "DEMO-1",
            "name": "Demo One",
            "m3u_url": "http://live.example.invalid/demo1.m3u8",
            "enabled": True,
            "catchup": {
                "enabled": True,
                "mode": "default",
                "source_template": "http://catchup.example.invalid/ch1/index.m3u8?playseek=${(b)yyyyMMddHHmmss}-${(e)yyyyMMddHHmmss}&accountinfo=ORIG_SECRET",
                "days": 7,
                "timezone": "Asia/Shanghai",
                "health": "ok",
            },
        }
    )

    client = TestClient(web_main.app)

    # Updating days while echoing masked '***' template preserves original raw secret
    put_resp = client.put(
        "/api/channels/DEMO-1/catchup",
        json={
            "enabled": True,
            "mode": "default",
            "source_template": "http://catchup.example.invalid/ch1/index.m3u8?playseek=${(b)yyyyMMddHHmmss}-${(e)yyyyMMddHHmmss}&accountinfo=***",
            "days": 14,
            "timezone": "Asia/Shanghai",
        },
    )
    assert put_resp.status_code == 200
    assert put_resp.json()["catchup"]["days"] == 14
    assert "ORIG_SECRET" not in put_resp.json()["catchup"]["source_template"]
    stored = db.channels.find_one({"channel_id": "DEMO-1"})
    assert "ORIG_SECRET" in stored["catchup"]["source_template"]

    # Failed catchup recording is cleanly reset & re-enqueued on re-submit
    failed_id = db.recordings.insert_one(
        {
            "channel_id": "DEMO-1",
            "program_title": "Previously Failed",
            "start_time": past_start,
            "end_time": past_end,
            "scheduled_start": past_start,
            "scheduled_end": past_end,
            "capture_mode": "catchup",
            "status": "failed",
            "retry_count": 3,
            "last_error": "timeout",
        }
    ).inserted_id
    retry_resp = client.post(
        "/api/catchup/recordings",
        json={
            "channel_id": "DEMO-1",
            "start_time": past_start.isoformat(),
            "end_time": past_end.isoformat(),
            "program_title": "Previously Failed",
        },
    )
    assert retry_resp.status_code == 201
    retry_body = retry_resp.json()
    assert retry_body["_id"] == str(failed_id)
    assert retry_body["status"] == "queued"
    assert retry_body["retried"] is True

    # Non-TS HTML error page with HTTP 200 is rejected by sync-byte check
    assert catchup_recorder._is_valid_ts_payload(b"<html>403 Forbidden</html>") is False
    assert catchup_recorder._is_valid_ts_payload(_make_ts_segment(0)) is True

