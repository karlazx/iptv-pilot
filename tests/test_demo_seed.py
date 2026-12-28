"""Unit tests for the royalty-free synthetic demo stream and database seeder."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from bson import ObjectId
from pymongo.errors import DuplicateKeyError

from scripts import demo_seed, demo_stream


class _MemoryCollection:
    def __init__(self) -> None:
        self.unique: tuple[str, ...] = ()
        self.rows: list[dict] = []

    def _matches(self, row: dict, query: dict) -> bool:
        if "$or" in query:
            return any(self._matches(row, clause) for clause in query["$or"])
        return all(row.get(k) == v for k, v in query.items())

    def update_one(self, query: dict, update: dict, upsert: bool = False):
        assert set(update) == {"$setOnInsert"}
        if upsert and not any(self._matches(row, query) for row in self.rows):
            doc = update["$setOnInsert"]
            if self.unique and any(
                all(row.get(k) == doc[k] for k in self.unique) for row in self.rows
            ):
                raise DuplicateKeyError("E11000 duplicate key", 11000)
            self.rows.append(dict(doc))

    def delete_many(self, query: dict):
        before = len(self.rows)
        self.rows = [row for row in self.rows if not self._matches(row, query)]
        return SimpleNamespace(deleted_count=before - len(self.rows))


class _MemoryDB:
    def __init__(self) -> None:
        self._collections: dict[str, _MemoryCollection] = {}

    def __getitem__(self, name: str) -> _MemoryCollection:
        return self._collections.setdefault(name, _MemoryCollection())


def test_demo_seed_is_idempotent_and_satisfies_traceable_evidence_contract(tmp_path: Path):
    db = _MemoryDB()
    fixed_now = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)

    first = demo_seed.seed_demo_database(
        db,
        recordings_root=tmp_path / "rec",
        watch_media_root=tmp_path / "watch",
        skip_media=True,
        now=fixed_now,
    )
    second = demo_seed.seed_demo_database(
        db,
        recordings_root=tmp_path / "rec",
        watch_media_root=tmp_path / "watch",
        skip_media=True,
        now=fixed_now,
    )

    assert first == second
    assert len(db["channels"].rows) == 3
    assert len(db["sources"].rows) == 6
    assert len(db["recordings"].rows) == 3
    assert len(db["transcripts"].rows) == 2
    assert len(db["summaries"].rows) == 2
    assert len(db["watch_rules"].rows) == 2
    assert len(db["watch_events"].rows) == 3

    # scripts/db/init_mongo.js enforces uniqueness on (summary_id, provider).
    summaries = {row["recording_id"]: row["_id"] for row in db["summaries"].rows}
    events = db["push_events"].rows
    assert len(events) == 2
    assert len({(row["summary_id"], row["provider"]) for row in events}) == len(events)
    assert all(row["summary_id"] == summaries[row["recording_id"]] for row in events)

    # Every summary evidence quote must be a verbatim substring of its referenced transcript segment.
    transcripts_by_rec = {row["recording_id"]: row for row in db["transcripts"].rows}
    for summary in db["summaries"].rows:
        assert summary["unlocated_points"] == []
        assert len(summary["chapters"]) >= 3
        assert summary["llm_usage"]["calls"] == 1
        seg_by_id = {seg["id"]: seg for seg in transcripts_by_rec[summary["recording_id"]]["segments"]}
        assert len(summary["evidence"]) >= 3
        for ev in summary["evidence"]:
            assert ev["segment_id"] in seg_by_id
            assert ev["quote"] in seg_by_id[ev["segment_id"]]["text"]

    # Every watch hit must expose available evidence clip + screenshots with future expiry.
    for event in db["watch_events"].rows:
        ev = event["evidence"]
        assert ev["state"] == "available"
        assert ev["expires_at"] > fixed_now
        assert ev["clip"]["relative_path"].startswith("evidence/")
        assert len(ev["screenshots"]) >= 1

    enriched = [e for e in db["watch_events"].rows if e.get("triage")]
    assert len(enriched) >= 2
    assert enriched[0]["epg_program"]["title"]
    assert enriched[0]["triage"]["headline"]
    assert len(enriched[0]["triage"]["brief_points"]) >= 2

    # At least one backup source demonstrates tiered failover cooldown.
    cooldown_sources = [s for s in db["sources"].rows if s.get("early_exit_cooldown_until")]
    assert len(cooldown_sources) == 1
    assert cooldown_sources[0]["early_exit_cooldown_until"] > fixed_now


def test_demo_seed_contains_zero_real_broadcasters_or_private_endpoints():
    dataset = demo_seed.build_demo_dataset()
    serialized = json.dumps(dataset, default=str, ensure_ascii=False)
    forbidden = (
        "CCTV",
        "东方卫视",
        "湖南卫视",
        "凤凰卫视",
        "udpxy",
        "192.168.",
        "10.0.",
        "6v1.cn",
        "iptv-pilot-private",
        "qdrant",
    )
    for token in forbidden:
        assert token.lower() not in serialized.lower(), f"Unexpected non-generic token in demo seed: {token}"


def test_demo_seed_english_locale_idempotent_and_traceable(tmp_path: Path):
    db = _MemoryDB()
    fixed_now = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)

    first = demo_seed.seed_demo_database(
        db,
        recordings_root=tmp_path / "rec",
        watch_media_root=tmp_path / "watch",
        skip_media=True,
        now=fixed_now,
        locale="en",
    )
    second = demo_seed.seed_demo_database(
        db,
        recordings_root=tmp_path / "rec",
        watch_media_root=tmp_path / "watch",
        skip_media=True,
        now=fixed_now,
        locale="en-US",
    )
    assert first == second
    assert len(db["channels"].rows) == 3
    assert len(db["summaries"].rows) == 2
    assert all(row["language"] == "en" for row in db["transcripts"].rows)
    assert any(
        row.get("time_rule", {}).get("timezone") == "UTC"
        for row in db["subscriptions"].rows
    )

    transcripts_by_rec = {row["recording_id"]: row for row in db["transcripts"].rows}
    for summary in db["summaries"].rows:
        assert summary["unlocated_points"] == []
        assert len(summary["chapters"]) >= 3
        assert summary["llm_usage"]["calls"] == 1
        seg_by_id = {seg["id"]: seg for seg in transcripts_by_rec[summary["recording_id"]]["segments"]}
        assert len(summary["evidence"]) >= 3
        for ev in summary["evidence"]:
            assert ev["segment_id"] in seg_by_id
            assert ev["quote"] in seg_by_id[ev["segment_id"]]["text"]


def test_demo_seed_english_zero_real_broadcasters():
    dataset = demo_seed.build_demo_dataset(locale="en")
    serialized = json.dumps(dataset, default=str, ensure_ascii=False)
    forbidden = (
        "CCTV",
        "udpxy",
        "192.168.",
        "10.0.",
        "6v1.cn",
        "iptv-pilot-private",
        "qdrant",
    )
    for token in forbidden:
        assert token.lower() not in serialized.lower(), f"Unexpected non-generic token in en demo seed: {token}"


def test_demo_stream_m3u_and_ffmpeg_command_are_self_contained(tmp_path: Path):
    m3u = demo_stream.render_demo_m3u("http://demo-streams:8099")
    assert m3u.startswith("#EXTM3U\n")
    assert "http://demo-streams:8099/demo-tech-live/index.m3u8" in m3u
    assert "http://demo-streams:8099/demo-science-brief/index.m3u8" in m3u
    assert "http://demo-streams:8099/demo-campus-lecture/index.m3u8" in m3u

    cmd = demo_stream.build_ffmpeg_hls_command("ffmpeg", demo_stream.DEMO_STREAMS[0], tmp_path, font_path=None)
    assert "-f" in cmd and "lavfi" in cmd
    assert "testsrc2=size=1280x720:rate=25" in cmd
    assert str(tmp_path / "index.m3u8") == cmd[-1]


@pytest.mark.parametrize("locale", ["zh-CN", "en"])
def test_demo_seed_preserves_edits_and_repairs_missing_rows(locale, tmp_path, monkeypatch):
    db = _MemoryDB()

    def seed(**kwargs):
        return demo_seed.seed_demo_database(
            db, locale=locale, recordings_root=tmp_path / "rec",
            watch_media_root=tmp_path / "watch", **kwargs,
        )

    def storage():
        return next(row for row in db["settings"].rows if row["key"] == "watch_storage")

    seed(skip_media=True)
    storage()["value"]["retention_days"] = 13
    original_note = db["bookmarks"].rows[0]["note"]
    db["bookmarks"].rows[0]["note"] = "edited sample"
    missing = db["channels"].rows.pop()
    custom = {"key": "custom", "value": 42}
    db["settings"].rows.append(custom)
    seed(skip_media=True)
    assert storage()["value"]["retention_days"] == 13
    assert db["bookmarks"].rows[0]["note"] == "edited sample"
    assert any(r["channel_id"] == missing["channel_id"] for r in db["channels"].rows)

    # A later media-enabled run must still generate missing files.
    monkeypatch.setattr(demo_seed, "resolve_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(demo_seed, "ffmpeg_environment", lambda binary: {})
    monkeypatch.setattr(
        demo_seed.subprocess, "run", lambda cmd, **kw: Path(cmd[-1]).write_bytes(b"x" * 2048)
    )
    seed()
    assert list(tmp_path.rglob("*.mp4")) and list(tmp_path.rglob("*.jpg"))
    assert storage()["value"]["retention_days"] == 13
    seed(reset=True, skip_media=True)
    assert storage()["value"]["retention_days"] == 7
    assert db["bookmarks"].rows[0]["note"] == original_note
    assert custom in db["settings"].rows


def test_demo_seed_protects_untagged_records_with_matching_keys():
    db = _MemoryDB()
    dataset = demo_seed.build_demo_dataset()
    keys = {"channels": "channel_id", "sources": "source_id", "settings": "key", "bookmarks": "_id"}
    for name, key in keys.items():
        db[name].rows.append({key: dataset[name][0][key], "note": "user record"})
    for reset in (False, True):
        demo_seed.seed_demo_database(db, skip_media=True, reset=reset)
        for name, key in keys.items():
            assert len(db[name].rows) == len(dataset[name])
            assert db[name].rows[0] == {key: dataset[name][0][key], "note": "user record"}


@pytest.mark.parametrize("locale", ["zh-CN", "en"])
@pytest.mark.parametrize("reset", [False, True])
def test_demo_seed_preserves_recreated_bookmark_and_finishes_settings(locale, reset):
    db = _MemoryDB()
    bookmarks = db["bookmarks"]
    bookmarks.unique = ("user", "item_type", "item_id")
    demo_seed.seed_demo_database(db, locale=locale, skip_media=True)
    sample = bookmarks.rows.pop()
    edited = {key: sample[key] for key in bookmarks.unique}
    edited.update(_id=ObjectId(), note="edited")
    bookmarks.rows.append(dict(edited))
    if not reset:
        db["settings"].rows.clear()

    demo_seed.seed_demo_database(db, locale=locale, skip_media=True, reset=reset)
    assert bookmarks.rows == [edited]
    assert {row["key"] for row in db["settings"].rows} == {"recording_encode", "watch_storage"}


@pytest.mark.parametrize(("name", "fields"), [
    ("sources", ("channel_id", "url_key")),
    ("epg_programs", ("channel_id", "start_time")),
    ("transcripts", ("recording_id",)),
    ("summaries", ("recording_id",)),
    ("push_events", ("summary_id", "provider")),
])
def test_demo_seed_respects_other_unique_indexes(name, fields):
    db = _MemoryDB()
    now = datetime(2026, 12, 10, tzinfo=UTC)
    samples = demo_seed.build_demo_dataset(now=now)[name]
    user_row = {key: samples[0][key] for key in fields}
    user_row["_id"] = ObjectId()
    if name == "sources":
        user_row["source_id"] = "custom"
    db[name].unique = fields
    db[name].rows.append(dict(user_row))
    for reset in (False, True):
        demo_seed.seed_demo_database(db, now=now, skip_media=True, reset=reset)
        assert db[name].rows[0] == user_row
        assert len(db[name].rows) == len(samples)


@pytest.mark.parametrize("reset", [False, True])
def test_demo_seed_bookmark_requires_full_business_key(reset):
    db = _MemoryDB()
    bookmarks = db["bookmarks"]
    bookmarks.unique = ("user", "item_type", "item_id")
    sample = demo_seed.build_demo_dataset()["bookmarks"][0]
    for field, value in (("user", "other"), ("item_type", "recording"), ("item_id", ObjectId())):
        row = {key: sample[key] for key in bookmarks.unique}
        row.update({field: value, "_id": ObjectId()})
        bookmarks.rows.append(row)
    demo_seed.seed_demo_database(db, skip_media=True, reset=reset)
    assert len(bookmarks.rows) == 4
    assert bookmarks.rows[-1]["_id"] == sample["_id"]


def test_demo_seed_propagates_unrelated_duplicate_key():
    db = _MemoryDB()
    db["bookmarks"].unique = ("user",)
    db["bookmarks"].rows.append({"_id": ObjectId(), "user": "default"})
    with pytest.raises(DuplicateKeyError):
        demo_seed.seed_demo_database(db, skip_media=True)
