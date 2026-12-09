"""Tests for rc.29 multi-part recording transcoding and safe original retirement."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

from pymongo.errors import DuplicateKeyError

from iptv_pilot.common.media_refs import MediaReader, reap_originals
from iptv_pilot.recorder import encoder
from iptv_pilot.recorder.partials import publish_partial


class _FakeCursor(list):
    def sort(self, *_args, **_kwargs):
        return self

    def limit(self, n):
        return _FakeCursor(self[:n])


def _get_field(row: dict, dotted: str):
    if "." not in dotted:
        return row.get(dotted), dotted in row
    head, tail = dotted.split(".", 1)
    val = row.get(head)
    if isinstance(val, list):
        found = [item.get(tail) for item in val if isinstance(item, dict) and tail in item]
        return found, bool(found)
    if isinstance(val, dict):
        return val.get(tail), tail in val
    return None, False


def _matches(row: dict, query: dict) -> bool:
    for key, cond in query.items():
        if key == "$or":
            if not any(_matches(row, sub) for sub in cond):
                return False
            continue
        if key == "$and":
            if not all(_matches(row, sub) for sub in cond):
                return False
            continue
        val, present = _get_field(row, key)
        if isinstance(cond, dict):
            for op, expected in cond.items():
                if op == "$exists":
                    if bool(present) != bool(expected):
                        return False
                elif op == "$in":
                    if val not in expected:
                        return False
                elif op == "$ne":
                    if val == expected:
                        return False
                elif op == "$gt":
                    if val is None or not (val > expected):
                        return False
                elif op == "$lte":
                    if val is None or not (val <= expected):
                        return False
                elif op == "$lt":
                    if val is None or not (val < expected):
                        return False
                elif op == "$regex":
                    flags = re.IGNORECASE if "i" in str(cond.get("$options", "")) else 0
                    if not isinstance(val, str) or not re.search(expected, val, flags):
                        return False
                elif op == "$options":
                    continue
                elif op == "$elemMatch":
                    if not isinstance(val, list) or not any(
                        isinstance(item, dict) and _matches(item, expected) for item in val
                    ):
                        return False
                elif op == "$not":
                    if isinstance(expected, dict) and "$elemMatch" in expected:
                        items = val if isinstance(val, list) else []
                        if any(isinstance(item, dict) and _matches(item, expected["$elemMatch"]) for item in items):
                            return False
        else:
            if val != cond:
                return False
    return True


class FakeCollection:
    def __init__(self, rows=None):
        self.rows = list(rows or [])

    def find_one(self, query=None, *_args, **_kwargs):
        query = query or {}
        for row in self.rows:
            if _matches(row, query):
                return row
        return None

    def find(self, query=None, *_args, **_kwargs):
        query = query or {}
        return _FakeCursor([row for row in self.rows if _matches(row, query)])

    def update_one(self, query, update, upsert=False):
        row = self.find_one(query)
        if row is None:
            if not upsert:
                return type("Result", (), {"matched_count": 0, "modified_count": 0, "upserted_id": None})()
            if "_id" in query and any(existing.get("_id") == query["_id"] for existing in self.rows):
                raise DuplicateKeyError("duplicate _id")
            row = {k: v for k, v in query.items() if not k.startswith("$") and not isinstance(v, dict)}
            if isinstance(update, dict) and "$setOnInsert" in update:
                row.update(update["$setOnInsert"])
            self.rows.append(row)
            upserted_id = row.get("_id", True)
            matched = 0
        else:
            upserted_id = None
            matched = 1
        if isinstance(update, dict):
            if "$set" in update:
                row.update(update["$set"])
            if "$unset" in update:
                for k in update["$unset"]:
                    row.pop(k, None)
            if "$push" in update:
                for k, v in update["$push"].items():
                    row.setdefault(k, []).append(v)
            if "$pull" in update:
                for k, cond in update["$pull"].items():
                    items = row.get(k)
                    if isinstance(items, list):
                        row[k] = [item for item in items if not (isinstance(item, dict) and _matches(item, cond))]
        return type("Result", (), {"matched_count": matched, "modified_count": matched, "upserted_id": upserted_id})()

    def update_many(self, query, update):
        modified = 0
        for row in self.rows:
            if _matches(row, query):
                if "$set" in update:
                    row.update(update["$set"])
                modified += 1
        return type("Result", (), {"matched_count": modified, "modified_count": modified})()


class FakeDatabase:
    def __init__(self, recordings=None, settings=None):
        self.recordings = FakeCollection(recordings)
        self.settings = FakeCollection(settings)
        self.media_readers = FakeCollection()


def test_multipart_encode_all_parts_and_reap_respects_asr_and_leases(tmp_path, monkeypatch):
    monkeypatch.setenv("RECORDINGS_ROOT", str(tmp_path))
    monkeypatch.setenv("FFMPEG_BIN", "/usr/bin/ffmpeg")
    monkeypatch.setattr(encoder, "_vaapi_available", lambda _exe, _dev: False)
    monkeypatch.setattr(encoder, "probe_duration", lambda _path: 60.0)
    monkeypatch.setattr(encoder, "duration_tolerance", lambda _db=None: 0.9)

    p1 = tmp_path / "show.part.saved-1.ts"
    p2 = tmp_path / "show.part.saved-2.ts"
    p3 = tmp_path / "show.ts"
    p1.write_bytes(b"a" * 20_000)
    p2.write_bytes(b"b" * 30_000)
    p3.write_bytes(b"c" * 40_000)

    encoded_inputs = []

    def fake_run(command, *, timeout, nice_value):
        src = Path(command[command.index("-i") + 1])
        out = Path(command[-1])
        encoded_inputs.append(src.name)
        out.write_bytes(b"m" * (src.stat().st_size // 4))

    monkeypatch.setattr(encoder, "_run_ffmpeg", fake_run)

    row = {
        "_id": "rec-multi-1",
        "status": "completed",
        "asr_enabled": True,
        "asr_state": "processing",
        "encode_status": "encoding",
        "encode_claim_id": "claim-1",
        "file_path": str(p3),
        "original_file_path": str(p3),
        "recording_parts": [
            {"id": "p1", "path": str(p1), "offset": 0, "duration": 60.0, "size_bytes": 20_000, "sealed": True},
            {"id": "p2", "path": str(p2), "offset": 65, "duration": 60.0, "size_bytes": 30_000, "sealed": True},
            {"id": "p3", "path": str(p3), "offset": 130, "duration": 60.0, "size_bytes": 40_000, "sealed": True},
        ],
    }
    db = FakeDatabase(recordings=[row])

    encoder.encode_recording(db, row, {"height": 720, "crf": 26, "keep_original": False, "skip_if_larger": True})

    assert encoded_inputs == [p1.name, p2.name, p3.name]
    saved = db.recordings.rows[0]
    assert saved["encode_status"] == "done"
    assert saved["keep_original"] is False
    assert saved["file_path"] == str(p3.with_suffix(".mp4"))
    assert saved["size_bytes"] == (20_000 + 30_000 + 40_000) // 4
    assert saved["original_size_bytes"] == 90_000
    assert saved["duration_sec"] == 180
    assert [Path(part["path"]).suffix for part in saved["recording_parts"]] == [".mp4", ".mp4", ".mp4"]

    # ASR is still processing, so all original .ts files MUST remain on disk.
    assert p1.is_file() and p2.is_file() and p3.is_file()
    assert saved.get("original_retired") is False

    # Now finish ASR, but hold an active MediaReader lease on p2.ts.
    saved["asr_state"] = "done"
    saved["status"] = "summarized"
    with MediaReader(db, str(p2)):
        reap_originals(db)
        assert not p1.exists()
        assert p2.is_file()  # Protected by active MediaReader lease
        assert not p3.exists()
        assert saved.get("original_retired") is False

    # Once lease is released, p2.ts is retired and original_retired flips to True.
    reap_originals(db)
    assert not p2.exists()
    assert saved["original_retired"] is True
    assert all(part["original_retired"] is True for part in saved["recording_parts"])


def test_historical_multipart_requeue_reuses_existing_mp4_and_reclaims_all_ts(tmp_path, monkeypatch):
    monkeypatch.setenv("RECORDINGS_ROOT", str(tmp_path))
    monkeypatch.setenv("FFMPEG_BIN", "/usr/bin/ffmpeg")
    monkeypatch.setattr(encoder, "_vaapi_available", lambda _exe, _dev: False)
    monkeypatch.setattr(encoder, "probe_duration", lambda _path: 120.0)
    monkeypatch.setattr(encoder, "duration_tolerance", lambda _db=None: 0.9)

    p1 = tmp_path / "hist.part.saved-1.ts"
    p2 = tmp_path / "hist.ts"
    p2_mp4 = tmp_path / "hist.mp4"
    p1.write_bytes(b"a" * 50_000)
    p2.write_bytes(b"b" * 80_000)
    p2_mp4.write_bytes(b"m" * 18_000)  # Last part was already encoded previously!

    encoded_inputs = []

    def fake_run(command, *, timeout, nice_value):
        src = Path(command[command.index("-i") + 1])
        out = Path(command[-1])
        encoded_inputs.append(src.name)
        out.write_bytes(b"m" * 12_000)

    monkeypatch.setattr(encoder, "_run_ffmpeg", fake_run)

    row = {
        "_id": "rec-hist-1",
        "status": "summarized",
        "asr_state": "done",
        "encode_status": "done",
        "encode_backend_used": "vaapi_full",
        "keep_original": True,
        "file_path": str(p2_mp4),
        "original_file_path": str(p2),
        "asr_source_path": str(p2),
        "recording_parts": [
            {"id": "p1", "path": str(p1), "offset": 0, "duration": 120.0, "size_bytes": 50_000, "sealed": True},
            {"id": "p2", "path": str(p2), "offset": 125, "duration": 120.0, "size_bytes": 80_000, "sealed": True},
        ],
    }
    db = FakeDatabase(recordings=[row])

    # requeue_pending discovers the historical multi-part doc.
    assert encoder.requeue_pending(db) == 1
    assert db.recordings.rows[0]["encode_status"] == "pending"

    # Simulate claim + encode.
    db.recordings.rows[0]["encode_status"] = "encoding"
    db.recordings.rows[0]["encode_claim_id"] = "claim-hist"
    encoder.encode_recording(db, db.recordings.rows[0], {"height": 720, "crf": 26, "keep_original": False})

    # ONLY p1 was transcoded; p2 reused its existing p2_mp4 without invoking ffmpeg.
    assert encoded_inputs == [p1.name]
    saved = db.recordings.rows[0]
    assert saved["encode_status"] == "done"
    assert saved["keep_original"] is False
    assert saved["original_retired"] is True
    assert saved["file_path"] == str(p2_mp4)
    assert saved["size_bytes"] == 12_000 + 18_000
    assert saved["recording_parts"][0]["path"] == str(p1.with_suffix(".mp4"))
    assert saved["recording_parts"][1]["path"] == str(p2_mp4)
    assert saved["recording_parts"][1]["encode_backend_used"] == "reused_mp4"
    # Both original .ts files have been safely retired while both .mp4 files exist.
    assert not p1.exists() and not p2.exists()
    assert p1.with_suffix(".mp4").is_file() and p2_mp4.is_file()

    # Subsequent requeue_pending does NOT re-queue it (no infinite loop).
    assert encoder.requeue_pending(db) == 0


def test_multipart_anti_bloat_keeps_skipped_part_and_avoids_requeue_loop(tmp_path, monkeypatch):
    monkeypatch.setenv("RECORDINGS_ROOT", str(tmp_path))
    monkeypatch.setenv("FFMPEG_BIN", "/usr/bin/ffmpeg")
    monkeypatch.setattr(encoder, "_vaapi_available", lambda _exe, _dev: False)
    monkeypatch.setattr(encoder, "probe_duration", lambda _path: 60.0)
    monkeypatch.setattr(encoder, "duration_tolerance", lambda _db=None: 0.9)

    p1 = tmp_path / "mix.part.saved-1.ts"
    p2 = tmp_path / "mix.ts"
    p1.write_bytes(b"a" * 10_000)  # Will bloat -> skipped
    p2.write_bytes(b"b" * 40_000)  # Will shrink -> done

    def fake_run(command, *, timeout, nice_value):
        src = Path(command[command.index("-i") + 1])
        out = Path(command[-1])
        if src == p1:
            out.write_bytes(b"z" * 15_000)  # Larger than source (both encode and remux)
        else:
            out.write_bytes(b"m" * 10_000)  # Smaller than source

    monkeypatch.setattr(encoder, "_run_ffmpeg", fake_run)

    row = {
        "_id": "rec-mix",
        "status": "summarized",
        "asr_state": "done",
        "encode_status": "encoding",
        "encode_claim_id": "claim-mix",
        "file_path": str(p2),
        "original_file_path": str(p2),
        "recording_parts": [
            {"id": "p1", "path": str(p1), "offset": 0, "duration": 60.0, "size_bytes": 10_000, "sealed": True},
            {"id": "p2", "path": str(p2), "offset": 65, "duration": 60.0, "size_bytes": 40_000, "sealed": True},
        ],
    }
    db = FakeDatabase(recordings=[row])

    encoder.encode_recording(db, row, {"height": 720, "crf": 26, "keep_original": False, "skip_if_larger": True})

    saved = db.recordings.rows[0]
    assert saved["encode_status"] == "done"
    assert saved["recording_parts"][0]["encode_status"] == "skipped"
    assert saved["recording_parts"][0]["path"] == str(p1)
    assert saved["recording_parts"][1]["encode_status"] == "done"
    assert saved["recording_parts"][1]["path"] == str(p2.with_suffix(".mp4"))
    # p1.ts is still active and MUST NOT be deleted; p2.ts is retired!
    assert p1.is_file()
    assert not p2.exists()
    assert p2.with_suffix(".mp4").is_file()
    assert saved["original_retired"] is True
    # Skipped part is NOT re-queued by requeue_pending.
    assert encoder.requeue_pending(db) == 0


def test_multipart_respects_user_keep_original_setting(tmp_path, monkeypatch):
    monkeypatch.setenv("RECORDINGS_ROOT", str(tmp_path))
    monkeypatch.setenv("FFMPEG_BIN", "/usr/bin/ffmpeg")
    monkeypatch.setattr(encoder, "_vaapi_available", lambda _exe, _dev: False)
    monkeypatch.setattr(encoder, "probe_duration", lambda _path: 60.0)
    monkeypatch.setattr(encoder, "duration_tolerance", lambda _db=None: 0.9)

    p1 = tmp_path / "keep.part.saved-1.ts"
    p1.write_bytes(b"a" * 30_000)

    def fake_run(command, *, timeout, nice_value):
        Path(command[-1]).write_bytes(b"m" * 8_000)

    monkeypatch.setattr(encoder, "_run_ffmpeg", fake_run)

    row = {
        "_id": "rec-keep",
        "status": "summarized",
        "asr_state": "done",
        "encode_status": "encoding",
        "encode_claim_id": "claim-keep",
        "file_path": str(p1),
        "recording_parts": [
            {"id": "p1", "path": str(p1), "offset": 0, "duration": 60.0, "size_bytes": 30_000, "sealed": True},
        ],
    }
    db = FakeDatabase(recordings=[row])
    encoder.encode_recording(db, row, {"height": 720, "crf": 26, "keep_original": True})

    saved = db.recordings.rows[0]
    assert saved["keep_original"] is True
    assert p1.is_file()
    assert p1.with_suffix(".mp4").is_file()


def test_publish_partial_does_not_force_keep_original(tmp_path):
    part_file = tmp_path / "partial.saved-1.ts"
    part_file.write_bytes(b"x" * 2048)
    now = datetime.now(UTC)
    row = {
        "_id": "rec-partial",
        "claim_id": "c-part",
        "start_time": now,
        "end_time": now,
        "recording_parts": [
            {
                "id": "p1",
                "path": str(part_file),
                "offset": 0,
                "duration": 60.0,
                "size_bytes": 2048,
                "sealed": True,
            }
        ],
    }
    db = FakeDatabase(recordings=[row])
    assert publish_partial(db, row, "stream ended") is True
    saved = db.recordings.rows[0]
    assert saved["encode_status"] == "pending"
    assert "keep_original" not in saved
