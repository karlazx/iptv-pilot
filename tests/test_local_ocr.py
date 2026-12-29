import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pymongo.errors import DuplicateKeyError

from iptv_pilot.llm import local_ocr as ocr
from iptv_pilot.llm.traceable import load_screen_text_track


def test_parts_and_consent(tmp_path, monkeypatch):
    path = tmp_path / "input.mp4"
    with pytest.raises(ValueError, match="missing local"):
        ocr.preview(dict(file_path=str(path), duration_sec=1))
    path.write_bytes(b"synthetic")
    recording = dict(recording_parts=[dict(path=str(path), offset=t, duration=1.5) for t in (4, 0)])
    db = SimpleNamespace(recordings=Mock(), screen_text_tracks=Mock())
    db.recordings.find_one.return_value = recording
    tracks = db.screen_text_tracks

    def process(parts, **kwargs):
        return dict(
            state="done",
            spans=[
                dict(part_id=p["id"], start=p["offset"], end=p["offset"] + 2, text=caption)
                for p in parts
            ],
        )

    caption = ""
    monkeypatch.setattr(ocr.child, "process_parts_in_process", process)
    assert not ocr.preview(recording)["has_screen_text"]
    with pytest.raises(ValueError):
        ocr.select_track(db, 1, ocr.preview(recording)["version"])
    caption = "Hello"
    result = ocr.preview(recording)
    assert [(s["start"], s["end"]) for s in result["spans"]] == [(0, 1.5), (4, 5.5)]
    with pytest.raises(ValueError):
        ocr.select_track(db, 1, "stale")
    tracks.insert_one.assert_not_called()
    version = result["version"]
    for enabled in (False, True):
        tracks.insert_one.side_effect = None
        options = {"allow_summary": True} if enabled else {}
        assert ocr.select_track(db, 1, version, **options) == "selected"
        doc = tracks.insert_one.call_args.args[0]
        tracks.find_one.return_value = doc
        assert load_screen_text_track(db, 1) == (result["spans"] if enabled else [])
        tracks.insert_one.side_effect = DuplicateKeyError("exists")
        assert ocr.select_track(db, 1, version, **options) == "unchanged"
        with pytest.raises(ValueError, match="protected"):
            ocr.select_track(db, 1, version, allow_summary=not enabled)
        assert doc["summary_hints_enabled"] is enabled
        for existing in ({"_id": 1}, dict(doc, spans=[])):
            tracks.find_one.return_value = existing
            with pytest.raises(ValueError, match="protected"):
                ocr.select_track(db, 1, version, **options)
    tracks.update_one.assert_not_called()
    tracks.replace_one.assert_not_called()


def test_permission():
    db = SimpleNamespace(screen_text_tracks=Mock())
    update = db.screen_text_tracks.update_one
    with pytest.raises(ValueError):
        ocr.set_summary_permission(db, 1, {"_id": 1}, enabled=True)
    update.assert_not_called()
    doc = dict(_id=1, source=ocr.SOURCE, schema_version=1, summary_hints_enabled=True)
    update.return_value.matched_count = 1
    ocr.set_summary_permission(db, 1, doc, enabled=False)
    query, change = update.call_args.args
    assert query["$expr"]["$eq"] == ["$$ROOT", {"$literal": doc}]
    assert change == {"$set": {"summary_hints_enabled": False}}
    update.return_value.matched_count = 0
    with pytest.raises(ValueError, match="changed"):
        ocr.set_summary_permission(db, 1, doc, enabled=True)


def test_system_probe(tmp_path, monkeypatch):
    from iptv_pilot.ocr import extract

    media = tmp_path / "video.mp4"
    media.write_bytes(b"synthetic")
    monkeypatch.setattr(extract.shutil, "which", lambda exe: exe)
    run = Mock(
        return_value=SimpleNamespace(
            returncode=0,
            stdout='{"streams":[{"width":320,"height":180}],"format":{"duration":"3"}}',
        )
    )
    monkeypatch.setattr(subprocess, "run", run)
    assert extract.probe_video(media).duration == 3
    cmd = run.call_args.args[0]
    assert cmd[0] == "ffprobe"
    assert cmd[cmd.index("-protocol_whitelist") + 1] == "file"
    assert "-format_whitelist" in cmd


def test_real_synthetic_movie(tmp_path, monkeypatch):
    from iptv_pilot.ocr import extract

    ffmpeg = pytest.importorskip("imageio_ffmpeg").get_ffmpeg_exe()
    pytest.importorskip("rapidocr_onnxruntime")
    cv2 = pytest.importorskip("cv2")
    import numpy as np

    media = tmp_path / "video.mp4"
    frame = np.zeros((360, 640, 3), np.uint8)
    cv2.putText(frame, "HELLO WORLD", (90, 310), 0, 2, (255, 255, 255), 3)
    subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "-s",
            "640x360",
            "-r",
            "1",
            "-i",
            "pipe:0",
            "-g",
            "1",
            str(media),
        ],
        input=frame.tobytes() * 2,
        check=True,
    )
    original = media.read_bytes()
    monkeypatch.setattr(extract.shutil, "which", lambda exe: None)
    assert extract.probe_video(media).width == 640
    result = ocr.preview(dict(file_path=str(media), duration_sec=2))
    assert "HELLO" in result["spans"][0]["text"].upper()
    assert media.read_bytes() == original


def test_invalid_parts_and_stale_media(tmp_path, monkeypatch):
    for path in ("https://example.invalid/test.mp4", "//example.invalid/share"):
        with pytest.raises(ValueError):
            ocr.preview(dict(file_path=path, duration_sec=2))
    media = tmp_path / "video.mp4"
    media.write_bytes(b"synthetic")
    part = dict(offset=0, duration=2, path=str(media))
    for rows in ([part, part], [dict(part, sealed=False)], [dict(part, duration=float("nan"))]):
        with pytest.raises(ValueError):
            ocr.preview(dict(recording_parts=rows))
    recording = dict(_id=1, recording_parts=[part])
    db = SimpleNamespace(recordings=Mock(), screen_text_tracks=Mock())
    db.recordings.find_one.return_value = recording
    process = Mock(
        return_value=dict(state="done", spans=[dict(part_id="0", start=0, end=0, text="Hello")])
    )
    monkeypatch.setattr(ocr.child, "process_parts_in_process", process)
    candidate = ocr.preview(recording)
    assert candidate == ocr.preview(recording)
    media.write_bytes(b"changed")
    with pytest.raises(ValueError, match="changed"):
        ocr.select_track(db, 1, candidate["version"])
    db.screen_text_tracks.insert_one.assert_not_called()
    process.return_value["state"] = "partial"
    with pytest.raises(ValueError, match="incomplete"):
        ocr.preview(recording)


def test_core_reuses_static_frames_and_respects_budget(monkeypatch):
    np = pytest.importorskip("numpy")
    from iptv_pilot.ocr import child
    from iptv_pilot.ocr.engine import OcrDetection
    from iptv_pilot.ocr.extract import ExtractedFrame, VideoMeta

    frame = np.zeros((90, 320, 3), dtype=np.uint8)

    def frames(path, layout, **options):
        assert options["max_frames"] == 2
        for pts in (0, 8):
            yield ExtractedFrame(pts, frame)

    monkeypatch.setattr(child, "probe_video", lambda path: VideoMeta(320, 180, 16, "synthetic"))
    monkeypatch.setattr(child, "iter_keyframe_strips", frames)
    engine = Mock()
    engine.recognize.return_value = [OcrDetection("Hello", 0.99, "bottom", (0.2, 0.7, 0.8, 0.9))]
    result = child.process_parts_in_process(
        [dict(id="b", offset=20, path="b"), dict(id="a", offset=0, path="a")],
        roi=(0, 0.18, 0.65, 1),
        config=ocr.OCRConfig(max_frames_per_recording=4),
        known_watermarks=set(),
        recognizer=engine,
    )
    assert engine.recognize.call_count == 2
    assert [(s["part_id"], s["start"], s["end"]) for s in result["spans"]] == [
        ("a", 0, 8),
        ("b", 20, 28),
    ]
