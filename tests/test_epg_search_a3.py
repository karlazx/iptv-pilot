"""Replica-set integration tests for Iteration 17 A3 (recent EPG search, pagination,
cross-day /api/epg overlap, catchup backfill guard, and EPG indexes).
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from bson import ObjectId
from fastapi.testclient import TestClient
from pymongo import MongoClient

from iptv_pilot.web import main as web_main
from iptv_pilot.web import pagination

DEFAULT_URI = "mongodb://127.0.0.1:27017/?replicaSet=rs0"


def _utc(year: int = 2026, month: int = 12, day: int = 17, hour: int = 12, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, 0, tzinfo=UTC)


@pytest.fixture
def database(monkeypatch):
    uri = os.getenv("TEST_MONGODB_URI", DEFAULT_URI)
    require_rs = os.getenv("TEST_REQUIRE_REPLICA_SET", "").strip().lower() in {"1", "true", "yes"}
    client = MongoClient(uri, serverSelectionTimeoutMS=2000)
    try:
        hello = client.admin.command("hello")
        if not hello.get("setName"):
            if require_rs:
                pytest.fail(f"MongoDB replica set required by TEST_REQUIRE_REPLICA_SET=1, got {hello}")
            pytest.skip("MongoDB is not running as a replica set")
    except Exception as exc:
        if require_rs:
            pytest.fail(f"MongoDB replica set required by TEST_REQUIRE_REPLICA_SET=1: {exc}")
        pytest.skip(f"MongoDB unavailable: {exc}")
    name = f"iptv_pilot_test_epg_a3_{uuid4().hex[:10]}"
    db = client[name]
    try:
        pagination.setup(db)
        monkeypatch.setattr(web_main, "database", db)
        yield db
    finally:
        client.drop_database(name)
        client.close()


def _seed_channels(db) -> None:
    db.channels.insert_many([
        {
            "channel_id": "CH-7D",
            "name": "Demo News 7D",
            "enabled": True,
            "catchup": {"enabled": True, "mode": "default", "source_template": "http://example.invalid/{utc}", "days": 7, "health": "ok"},
        },
        {
            "channel_id": "CH-7D-B",
            "name": "Demo Biz 7D",
            "enabled": True,
            "catchup": {"enabled": True, "mode": "default", "source_template": "http://example.invalid/{utc}", "days": 7, "health": "ok"},
        },
        {
            "channel_id": "CH-3D",
            "name": "Demo Doc 3D",
            "enabled": True,
            "catchup": {"enabled": True, "mode": "default", "source_template": "http://example.invalid/{utc}", "days": 3, "health": "ok"},
        },
        {
            "channel_id": "CH-AUTH-EXP",
            "name": "Demo Auth Expired",
            "enabled": True,
            "catchup": {"enabled": True, "mode": "default", "source_template": "http://example.invalid/{utc}", "days": 7, "health": "auth_expired"},
        },
        {
            "channel_id": "CH-NO-CATCHUP",
            "name": "Demo Live Only",
            "enabled": True,
            "catchup": {"enabled": False},
        },
    ])


def _seed_mixed_corpus(db, now: datetime) -> dict[str, list[str]]:
    """Seed >= 200 historical items plus live, catchup-ready, expired, auth_expired, and upcoming rows."""
    docs: list[dict] = []
    ids_by_bucket: dict[str, list[str]] = {
        "live": [],
        "catchup": [],
        "upcoming": [],
        "history": [],
    }

    # 1. Historical archive: 210 shows from 10 to 30 days ago on CH-7D -> bucket=history
    for i in range(210):
        oid = ObjectId()
        start = now - timedelta(days=10, hours=i * 2)
        docs.append({
            "_id": oid,
            "channel_id": "CH-7D",
            "title": f"晚间新闻档案 {i:03d}",
            "description": "archive news",
            "start_time": start,
            "end_time": start + timedelta(minutes=30),
        })
        ids_by_bucket["history"].append(str(oid))

    # 2. Expired on 3-day channel (4 days ago -> >3d -> history, NOT recent catchup!)
    expired_3d = ObjectId()
    docs.append({
        "_id": expired_3d,
        "channel_id": "CH-3D",
        "title": "晚间新闻专题 3D过期",
        "description": "outside 3d catchup",
        "start_time": now - timedelta(days=4),
        "end_time": now - timedelta(days=4) + timedelta(minutes=45),
    })
    ids_by_bucket["history"].append(str(expired_3d))

    # 3. auth_expired channel ended yesterday -> history (catchup_available=False)
    auth_exp = ObjectId()
    docs.append({
        "_id": auth_exp,
        "channel_id": "CH-AUTH-EXP",
        "title": "晚间新闻 鉴权失效频道",
        "description": "auth expired yesterday",
        "start_time": now - timedelta(hours=20),
        "end_time": now - timedelta(hours=19),
    })
    ids_by_bucket["history"].append(str(auth_exp))

    # 4. Catchup-disabled channel ended yesterday -> history
    no_cu = ObjectId()
    docs.append({
        "_id": no_cu,
        "channel_id": "CH-NO-CATCHUP",
        "title": "晚间新闻 无回放源频道",
        "description": "no catchup yesterday",
        "start_time": now - timedelta(hours=18),
        "end_time": now - timedelta(hours=17),
    })
    ids_by_bucket["history"].append(str(no_cu))

    # 5. Ended shows within catchup windows -> bucket=catchup (ordered start DESC, _id DESC)
    cu_2d_3d = ObjectId()
    docs.append({
        "_id": cu_2d_3d,
        "channel_id": "CH-3D",
        "title": "晚间新闻 两天前3D可回放",
        "description": "within 3d",
        "start_time": now - timedelta(days=2),
        "end_time": now - timedelta(days=2) + timedelta(minutes=30),
    })
    cu_5d_7d = ObjectId()
    docs.append({
        "_id": cu_5d_7d,
        "channel_id": "CH-7D",
        "title": "晚间新闻 五天前7D可回放",
        "description": "within 7d",
        "start_time": now - timedelta(days=5),
        "end_time": now - timedelta(days=5) + timedelta(minutes=30),
    })
    # Two multi-channel programs at the exact same start_time -> deterministic _id tie-break
    cu_same_a = ObjectId()
    cu_same_b = ObjectId()
    same_start = now - timedelta(hours=3)
    docs.append({
        "_id": cu_same_a,
        "channel_id": "CH-7D",
        "title": "晚间新闻 同刻焦点 A",
        "description": "same start A",
        "start_time": same_start,
        "end_time": same_start + timedelta(minutes=30),
    })
    docs.append({
        "_id": cu_same_b,
        "channel_id": "CH-7D-B",
        "title": "晚间新闻 同刻焦点 B",
        "description": "same start B",
        "start_time": same_start,
        "end_time": same_start + timedelta(minutes=30),
    })
    ids_by_bucket["catchup"] = [str(cu_same_b), str(cu_same_a), str(cu_2d_3d), str(cu_5d_7d)]

    # 6. Two currently airing live shows (including one on CH-7D-B starting earlier) -> bucket=live
    live_earlier = ObjectId()
    live_later = ObjectId()
    docs.append({
        "_id": live_earlier,
        "channel_id": "CH-7D-B",
        "title": "晚间新闻 正在直播早班",
        "description": "live earlier",
        "start_time": now - timedelta(minutes=25),
        "end_time": now + timedelta(minutes=5),
    })
    docs.append({
        "_id": live_later,
        "channel_id": "CH-7D",
        "title": "晚间新闻 正在直播档",
        "description": "live later",
        "start_time": now - timedelta(minutes=10),
        "end_time": now + timedelta(minutes=20),
    })
    ids_by_bucket["live"] = [str(live_later), str(live_earlier)]

    # 7. Upcoming within 2 days -> bucket=upcoming (ASC order), plus far future (>2d) ignored by recent
    up_soon = ObjectId()
    up_tomorrow = ObjectId()
    up_far = ObjectId()
    docs.append({
        "_id": up_soon,
        "channel_id": "CH-7D",
        "title": "晚间新闻 即将开播",
        "description": "upcoming +1h",
        "start_time": now + timedelta(hours=1),
        "end_time": now + timedelta(hours=2),
    })
    docs.append({
        "_id": up_tomorrow,
        "channel_id": "CH-7D",
        "title": "晚间新闻 明日预告",
        "description": "upcoming +1d",
        "start_time": now + timedelta(days=1),
        "end_time": now + timedelta(days=1, hours=1),
    })
    docs.append({
        "_id": up_far,
        "channel_id": "CH-7D",
        "title": "晚间新闻 五天后远期",
        "description": "beyond +2d upcoming",
        "start_time": now + timedelta(days=5),
        "end_time": now + timedelta(days=5, hours=1),
    })
    ids_by_bucket["upcoming"] = [str(up_soon), str(up_tomorrow)]

    db.epg_programs.insert_many(docs)
    return ids_by_bucket


def test_a3_epg_indexes_are_created(database):
    names = set(database.epg_programs.index_information().keys())
    assert "start_time_-1__id_-1" in names
    assert "channel_id_1_start_time_-1__id_-1" in names
    assert "end_time_1_start_time_-1__id_-1" in names


def test_a3_backward_compatible_list_search_does_not_starve_recent_behind_200_old_rows(database, monkeypatch):
    _seed_channels(database)
    now = _utc(2026, 12, 17, 12, 0)
    buckets = _seed_mixed_corpus(database, now)
    monkeypatch.setattr(web_main, "_epg_now", lambda: now)

    client = TestClient(web_main.app)
    resp = client.get("/api/epg/search", params={"q": "晚间新闻", "limit": 10})
    assert resp.status_code == 200
    rows = resp.json()
    assert isinstance(rows, list)
    assert len(rows) == 10
    returned_ids = [r["_id"] for r in rows]
    # All recent items (2 live + 4 catchup + 2 upcoming = 8) appear BEFORE archive rows!
    expected_recent_prefix = buckets["live"] + buckets["catchup"] + buckets["upcoming"]
    assert returned_ids[:len(expected_recent_prefix)] == expected_recent_prefix

    # Verify live / upcoming backfill flags
    assert rows[0]["epg_status"] == "live"
    assert rows[0]["catchup_ended"] is False
    upcoming_row = next(r for r in rows if r["_id"] == buckets["upcoming"][0])
    assert upcoming_row["epg_status"] == "upcoming"
    assert upcoming_row["catchup_available"] is False
    assert upcoming_row["catchup_ended"] is False


def test_a3_paged_search_partitions_cursor_stability_channel_filter_and_validation(database, monkeypatch):
    _seed_channels(database)
    now = _utc(2026, 12, 17, 12, 0)
    buckets = _seed_mixed_corpus(database, now)
    current_clock = [now]
    monkeypatch.setattr(web_main, "_epg_now", lambda: current_clock[0])

    client = TestClient(web_main.app)

    # Full sweep over window=recent with small page limit=3 while wall clock moves +90s mid-sweep
    recent_ids: list[str] = []
    cursor: str | None = None
    for page_no in range(10):
        params = {"q": "晚间新闻", "window": "recent", "limit": 3, "paged": 1}
        if cursor:
            params["cursor"] = cursor
        res = client.get("/api/epg/search", params=params)
        assert res.status_code == 200
        body = res.json()
        assert body["window"] == "recent"
        recent_ids.extend(item["_id"] for item in body["items"])
        # Advance wall clock after page 1: anchor in cursor keeps page boundaries identical!
        current_clock[0] = now + timedelta(seconds=90 * (page_no + 1))
        if not body["has_more"]:
            assert body["next_cursor"] is None
            break
        cursor = body["next_cursor"]
        assert cursor is not None

    expected_recent = buckets["live"] + buckets["catchup"] + buckets["upcoming"]
    assert recent_ids == expected_recent
    assert len(recent_ids) == len(set(recent_ids))

    # Page 1 again to get a valid cursor for tamper/mismatch validation
    p1 = client.get("/api/epg/search", params={"q": "晚间新闻", "window": "recent", "limit": 3, "paged": 1}).json()
    valid_cursor = p1["next_cursor"]

    # Cursor rejected if filter changes (q, channel, window) or tampered or paged=False
    assert client.get("/api/epg/search", params={"q": "不同词", "window": "recent", "paged": 1, "cursor": valid_cursor}).status_code == 400
    assert client.get("/api/epg/search", params={"q": "晚间新闻", "channel": "CH-7D", "window": "recent", "paged": 1, "cursor": valid_cursor}).status_code == 400
    assert client.get("/api/epg/search", params={"q": "晚间新闻", "window": "history", "paged": 1, "cursor": valid_cursor}).status_code == 400
    assert client.get("/api/epg/search", params={"q": "晚间新闻", "window": "recent", "paged": 1, "cursor": valid_cursor[:-2] + "!!"}).status_code == 400
    assert client.get("/api/epg/search", params={"q": "晚间新闻", "cursor": valid_cursor}).status_code == 400

    # Channel filter applied in DB before truncation: CH-3D should return only CH-3D (1 recent catchup, 0 starved by CH-7D)
    ch3d_recent = client.get("/api/epg/search", params={"q": "晚间新闻", "channel": "CH-3D", "window": "recent", "paged": 1}).json()
    assert [it["_id"] for it in ch3d_recent["items"]] == [buckets["catchup"][2]]
    assert ch3d_recent["items"][0]["catchup_available"] is True

    ch3d_history = client.get("/api/epg/search", params={"q": "晚间新闻", "channel": "CH-3D", "window": "history", "paged": 1}).json()
    assert len(ch3d_history["items"]) == 1
    assert ch3d_history["items"][0]["catchup_available"] is False

    # Full sweep over window=history (210 archive + 3 expired/auth_expired/disabled = 213 rows)
    current_clock[0] = now
    history_ids: list[str] = []
    hist_cursor: str | None = None
    while True:
        params = {"q": "晚间新闻", "window": "history", "limit": 50, "paged": 1}
        if hist_cursor:
            params["cursor"] = hist_cursor
        hres = client.get("/api/epg/search", params=params)
        assert hres.status_code == 200
        hbody = hres.json()
        history_ids.extend(item["_id"] for item in hbody["items"])
        if not hbody["has_more"]:
            break
        hist_cursor = hbody["next_cursor"]

    assert len(history_ids) == 213
    assert len(set(history_ids)) == 213
    assert set(history_ids) == set(buckets["history"])


def test_a3_epg_day_endpoint_includes_cross_day_overlapping_programs(database, monkeypatch):
    _seed_channels(database)
    # Local 2026-12-17 23:30 Asia/Shanghai == 2026-12-17 15:30 UTC
    # Crosses midnight into 2026-12-18 00:30 Asia/Shanghai == 2026-12-17 16:30 UTC
    cross_start = datetime(2026, 12, 17, 15, 30, 0, tzinfo=UTC)
    cross_end = datetime(2026, 12, 17, 16, 30, 0, tzinfo=UTC)
    next_show_start = datetime(2026, 12, 17, 16, 30, 0, tzinfo=UTC)
    next_show_end = datetime(2026, 12, 17, 17, 30, 0, tzinfo=UTC)
    database.epg_programs.insert_many([
        {"channel_id": "CH-7D", "title": "跨零点晚间特别节目", "start_time": cross_start, "end_time": cross_end},
        {"channel_id": "CH-7D", "title": "凌晨新闻", "start_time": next_show_start, "end_time": next_show_end},
    ])
    monkeypatch.setattr(web_main, "_epg_now", lambda: cross_end + timedelta(hours=1))

    client = TestClient(web_main.app)
    day1 = client.get("/api/epg", params={"channel": "CH-7D", "date": "2026-12-17"}).json()
    day2 = client.get("/api/epg", params={"channel": "CH-7D", "date": "2026-12-18"}).json()

    assert [r["title"] for r in day1] == ["跨零点晚间特别节目"]
    assert [r["title"] for r in day2] == ["跨零点晚间特别节目", "凌晨新闻"]
