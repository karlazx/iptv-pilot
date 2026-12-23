from fastapi.testclient import TestClient

from iptv_pilot.sources.importing import apply_import
from iptv_pilot.web import main as web
from tests.test_catchup import _FakeDatabase


def test_channel_list_preserves_category_without_exposing_raw_metadata(monkeypatch):
    db = _FakeDatabase()
    db.channels.insert_one({
        "channel_id": "123", "name": "Example", "enabled": True,
        "m3u_url": "https://example.invalid/live",
        "raw_m3u": {"group-title": "央视频道", "private": "secret"},
    })
    monkeypatch.setattr(web, "database", db)
    client = TestClient(web.app)
    row = client.get("/api/channels").json()[0]
    assert row["category"] == client.get("/api/channels/admin").json()[0]["category"] == "央视频道"
    assert "raw_m3u" not in row


def test_import_activates_epg_only_channels_except_explicitly_disabled():
    db = _FakeDatabase()
    for cid, disabled in [("123", False), ("456", True)]:
        db.channels.insert_one({
            "channel_id": cid, "name": f"Example {cid}", "enabled": False,
            "disabled": disabled, "epg_source": "xmltv",
        })
    content = (
        '#EXTM3U\n#EXTINF:-1 tvg-id="123",Example 123\nhttps://example.invalid/1\n'
        '#EXTINF:-1 tvg-id="456",Example 456\nhttps://example.invalid/2\n'
    )
    apply_import(db, content=content, import_mode="preferred_live")
    assert db.channels.find_one({"channel_id": "123"})["enabled"] is True
    assert db.channels.find_one({"channel_id": "456"})["enabled"] is False
