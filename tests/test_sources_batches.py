"""Tests for local M3U/TXT upload, first-time channel creation, and source batch management."""

from __future__ import annotations

from fastapi.testclient import TestClient

from iptv_pilot.sources import store
from iptv_pilot.sources.m3u import parse_m3u_text
from iptv_pilot.web import main as web_main
from tests.test_catchup import _FakeDatabase


def test_parse_txt_genre_format_and_multi_url_lines():
    txt = (
        "央视频道,#genre#\n"
        "Demo News,http://a.example.invalid/1.m3u8#http://b.example.invalid/1.m3u8\n"
        "卫视频道,#genre#\n"
        "Demo Sports,http://a.example.invalid/2.m3u8\n"
    )
    entries = parse_m3u_text(txt)
    assert len(entries) == 3
    assert entries[0].name == "Demo News"
    assert entries[0].group == "央视频道"
    assert entries[0].url == "http://a.example.invalid/1.m3u8"
    assert entries[1].url == "http://b.example.invalid/1.m3u8"
    assert entries[2].group == "卫视频道"


def test_first_time_upload_creates_channels_batches_and_supports_batch_operations(monkeypatch):
    db = _FakeDatabase()
    monkeypatch.setattr(web_main, "database", db)
    client = TestClient(web_main.app)

    # 1. Brand-new user uploads local M3U content with preferred_live + create_missing_channels
    m3u_a = (
        "#EXTM3U\n"
        '#EXTINF:-1 tvg-id="DEMO-1" group-title="央视频道" catchup="default" catchup-days="7" '
        'catchup-source="http://cu.example.invalid/1/index.m3u8?playseek=${(b)yyyyMMddHHmmss}-${(e)yyyyMMddHHmmss}&token=TOK1",Demo One\n'
        "http://batch-a.example.invalid/1.m3u8\n"
        '#EXTINF:-1 tvg-id="DEMO-2" group-title="卫视频道",Demo Two\n'
        "http://batch-a.example.invalid/2.m3u8\n"
    )
    prev = client.post(
        "/api/sources/import",
        json={
            "content": m3u_a,
            "filename": "home-iptv.m3u",
            "import_mode": "preferred_live",
            "create_missing_channels": True,
            "dry_run": True,
        },
    )
    assert prev.status_code == 200
    prev_data = prev.json()
    assert prev_data["batch_name"] == "home-iptv"
    assert prev_data["counts"]["create_channel"] == 2
    assert "TOK1" not in str(prev_data)

    applied = client.post(
        "/api/sources/import",
        json={
            "content": m3u_a,
            "filename": "home-iptv.m3u",
            "import_mode": "preferred_live",
            "create_missing_channels": True,
            "dry_run": False,
        },
    )
    assert applied.status_code == 200
    app_data = applied.json()
    assert app_data["channels_created"] == 2
    assert app_data["created"] == 2
    assert app_data["promoted"] == 2
    assert app_data["catchup_updated"] == 1

    # 2. Second upload as backup_live creates a separate batch without disabling batch A
    m3u_b = (
        "央视频道,#genre#\n"
        "Demo One,http://batch-b.example.invalid/1.m3u8\n"
        "Demo Two,http://batch-b.example.invalid/2.m3u8\n"
    )
    applied_b = client.post(
        "/api/sources/import",
        json={
            "content": m3u_b,
            "batch_name": "backup-set",
            "import_mode": "backup_live",
            "dry_run": False,
        },
    )
    assert applied_b.status_code == 200
    assert applied_b.json()["created"] == 2

    # 3. GET /api/sources/batches reports both batches + catchup summary accurately
    batches_resp = client.get("/api/sources/batches")
    assert batches_resp.status_code == 200
    bdata = batches_resp.json()
    by_key = {b["key"]: b for b in bdata["batches"]}
    assert by_key["home-iptv"]["source_count"] == 2
    assert by_key["home-iptv"]["preferred_count"] == 2
    assert by_key["backup-set"]["source_count"] == 2
    assert by_key["backup-set"]["preferred_count"] == 0
    assert bdata["catchup_summary"]["channels_enabled"] == 1
    assert bdata["catchup_summary"]["batches"][0]["batch_name"] == "home-iptv"

    # 4. Paginated /api/library/sources supports filtering by batch group
    lib_b = client.get("/api/library/sources", params={"group": "backup-set"})
    assert lib_b.status_code == 200
    items_b = lib_b.json()["items"]
    assert len(items_b) == 2
    assert all(item["group"]["key"] == "backup-set" for item in items_b)

    # 5. Batch set-preferred promotes backup-set across both channels
    pref_resp = client.post("/api/sources/batches/preferred", json={"batch_key": "backup-set"})
    assert pref_resp.status_code == 200
    assert pref_resp.json()["updated_channels"] == 2

    batches_after_pref = {b["key"]: b for b in client.get("/api/sources/batches").json()["batches"]}
    assert batches_after_pref["backup-set"]["preferred_count"] == 2
    assert batches_after_pref["home-iptv"]["preferred_count"] == 0

    # 6. Batch toggle disables & re-enables backup-set
    dis_resp = client.post("/api/sources/batches/toggle", json={"batch_key": "backup-set", "enabled": False})
    assert dis_resp.status_code == 200
    assert dis_resp.json()["modified"] == 2

    # 7. Batch delete removes backup-set cleanly and promotes home-iptv back to preferred!
    del_resp = client.post("/api/sources/batches/delete", json={"batch_key": "backup-set"})
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] == 2
    assert del_resp.json()["affected_channels"] == 2

    ch1 = db.channels.find_one({"channel_id": "DEMO-1"})
    remaining_s1 = db.sources.find_one({"channel_id": "DEMO-1"})
    assert ch1["preferred_source_id"] == remaining_s1["source_id"]

    # 8. Seed batch cannot be batch-deleted (409)
    store.create_source(
        db,
        channel_id="DEMO-1",
        url="http://seed.example.invalid/1.m3u8",
        label="Seed Line",
        origin="seed",
        provider="iptv-api",
    )
    seed_del = client.post("/api/sources/batches/delete", json={"batch_key": "iptv-api"})
    assert seed_del.status_code == 409

    # 9. Single source create with set_preferred=True promotes immediately
    add_pref = client.post(
        "/api/sources",
        json={
            "name": "Manual Primary",
            "url": "http://manual.example.invalid/1.m3u8",
            "channel_id": "DEMO-1",
            "set_preferred": True,
        },
    )
    assert add_pref.status_code == 201
    new_sid = add_pref.json()["source_id"]
    assert db.channels.find_one({"channel_id": "DEMO-1"})["preferred_source_id"] == new_sid

    # 10. Clear catchup batch unbinds catchup without touching live sources
    cu_clear = client.post("/api/sources/catchup/clear", json={"batch_name": "home-iptv"})
    assert cu_clear.status_code == 200
    assert cu_clear.json()["cleared"] == 1
    assert "catchup" not in db.channels.find_one({"channel_id": "DEMO-1"})
    assert db.sources.count_documents({"channel_id": "DEMO-1"}) >= 1
