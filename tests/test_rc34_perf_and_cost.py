"""Tests for Iteration 12: compact single-pass LLM summary, token usage accounting, and SenseVoiceSmall ASR."""

from __future__ import annotations

import json
import sys
from types import SimpleNamespace

import httpx
import numpy as np
import pytest
from bson import ObjectId
from openai import OpenAI

from iptv_pilot.asr import inference
from iptv_pilot.asr.sensevoice import SenseVoiceEngine
from iptv_pilot.llm import providers, traceable
from iptv_pilot.settings import load_asr, load_llm


class _FakeCol:
    def __init__(self, rows: list[dict] | None = None) -> None:
        self.rows = list(rows or [])

    def find_one(self, query, *_args, **_kwargs):
        for row in self.rows:
            if all(row.get(k) == v for k, v in query.items()):
                return row
        return None

    def update_one(self, query, update, upsert=False):
        row = self.find_one(query)
        if row is None:
            if not upsert:
                return SimpleNamespace(matched_count=0)
            row = dict(query)
            self.rows.append(row)
        if "$setOnInsert" in update:
            for k, v in update["$setOnInsert"].items():
                row.setdefault(k, v)
        if "$set" in update:
            row.update(update["$set"])
        return SimpleNamespace(matched_count=1)


def test_long_multi_hour_transcript_fits_in_single_compact_llm_call_and_records_usage(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "custom")
    monkeypatch.setenv("LLM_MODEL", "synthetic-model")
    monkeypatch.setenv("LLM_API_KEY", "synthetic-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://llm.example/v1")
    monkeypatch.setenv("LLM_MAX_INPUT_CHARS", "60000")

    rec_id = ObjectId()
    recording = {"_id": rec_id}
    # 24 segments spread across 2 full hours (7200s); previously forced 24+ map calls.
    segments = traceable.identify([
        {"start": float(i * 300), "end": float(i * 300 + 20), "text": f"第{i}段测试新闻报道内容，包含具体事实。"}
        for i in range(24)
    ])
    db = SimpleNamespace(analysis_notes=_FakeCol(), screen_text_tracks=_FakeCol())

    captured = []

    def respond(request):
        body = json.loads(request.content)
        captured.append(body)
        content = {
            "summary_text": "全片单次摘要。",
            "key_points": ["要点一", "要点二"],
            "entities": ["测试实体"],
            "follow_up": "",
            "evidence": [
                {"point_index": 0, "segment_id": 0, "quote": "第0段测试新闻报道内容"},
                {"point_index": 1, "segment_id": "23", "quote": "第23段测试新闻报道内容"},
            ],
        }
        return httpx.Response(200, json={
            "id": "synthetic",
            "object": "chat.completion",
            "created": 0,
            "model": "synthetic-model",
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": json.dumps(content, ensure_ascii=False)},
                "finish_reason": "stop",
            }],
            "usage": {
                "prompt_tokens": 1200,
                "completion_tokens": 350,
                "total_tokens": 1550,
                "prompt_tokens_details": {"cached_tokens": 400},
                "completion_tokens_details": {"reasoning_tokens": 50},
            },
        })

    clients = []

    def make_client(**kwargs):
        instance = OpenAI(**kwargs, http_client=httpx.Client(transport=httpx.MockTransport(respond)))
        clients.append(instance)
        return instance

    monkeypatch.setattr(providers, "OpenAI", make_client)
    try:
        provider = providers.create_provider()
        result = traceable.final_summary(
            db,
            recording,
            {"segments": segments, "full_text": " ".join(s["text"] for s in segments), "revision": 0},
            provider,
        )
    finally:
        for instance in clients:
            instance.close()

    assert len(captured) == 1
    user_msg = captured[0]["messages"][1]["content"]
    assert "0|第0段测试新闻报道内容" in user_msg
    assert "23|第23段测试新闻报道内容" in user_msg
    # Canonical 20-char hashes must NOT bloat the wire payload.
    assert segments[0]["id"] not in user_msg
    assert [e["segment_id"] for e in result["evidence"]] == [segments[0]["id"], segments[23]["id"]]
    assert result["unlocated_points"] == []
    assert result["llm_usage"] == {
        "calls": 1,
        "prompt_tokens": 1200,
        "cached_prompt_tokens": 400,
        "uncached_prompt_tokens": 800,
        "completion_tokens": 350,
        "reasoning_tokens": 50,
        "total_tokens": 1550,
    }


def test_default_polling_intervals_are_responsive(monkeypatch):
    monkeypatch.delenv("LLM_POLL_SECONDS", raising=False)
    monkeypatch.delenv("ASR_POLL_SECONDS", raising=False)
    assert load_llm(None)["poll_seconds"] == 3.0
    assert load_asr(None)["poll_seconds"] == 3.0


def test_watch_word_timestamps_decoupled_when_no_enabled_watch_rules(monkeypatch):
    monkeypatch.setenv("WATCH_ENABLED", "true")
    monkeypatch.delenv("LIVE_ASR_ENABLED", raising=False)
    empty_db = SimpleNamespace(watch_rules=_FakeCol([]), settings=_FakeCol([]))
    active_db = SimpleNamespace(watch_rules=_FakeCol([{"_id": "r1", "enabled": True}]), settings=_FakeCol([]))
    assert inference._watch_needs_words(empty_db) is False
    assert inference._watch_needs_words(active_db) is True


def test_sherpa_sensevoice_backend_runs_batch_size_1_and_supports_words(monkeypatch, tmp_path):
    monkeypatch.setattr(inference, "_session", None)
    monkeypatch.setattr(inference, "_session_key", None)
    model_dir = tmp_path / "sense-voice"
    model_dir.mkdir()
    (model_dir / "model.int8.onnx").write_bytes(b"fake-onnx")
    (model_dir / "tokens.txt").write_text("0 <blk>\n", encoding="utf-8")
    vad_file = model_dir / "silero_vad.onnx"
    vad_file.write_bytes(b"fake-vad")

    monkeypatch.setenv("ASR_BACKEND", "sherpa_sensevoice")
    monkeypatch.setenv("ASR_SENSEVOICE_MODEL", str(model_dir))
    monkeypatch.setenv("ASR_CPU_THREADS", "4")

    decode_calls = []

    class FakeStream:
        def __init__(self):
            self.result = SimpleNamespace(
                text="合成中英测试 AI",
                tokens=["合成", "中英", "测试", "AI"],
                timestamps=[0.0, 0.3, 0.6, 0.9],
            )

        def accept_waveform(self, sr, samples):
            self.sr = sr
            self.samples = samples

    class FakeRecognizer:
        @classmethod
        def from_sense_voice(cls, **kwargs):
            cls.init_kwargs = kwargs
            return cls()

        def create_stream(self):
            return FakeStream()

        def decode_stream(self, stream):
            decode_calls.append(stream)

        def decode_streams(self, streams):
            raise AssertionError("Must never use mix-length batch decode_streams")

    class FakeVadCfg:
        def __init__(self):
            self.silero_vad = SimpleNamespace(window_size=512)
            self.sample_rate = 16000

    class FakeVad:
        def __init__(self, cfg, buffer_size_in_seconds=120):
            self._items = []
            self._flushed = False

        def accept_waveform(self, frame):
            pass

        def flush(self):
            if not self._flushed:
                self._flushed = True
                self._items.append(SimpleNamespace(start=16000, samples=np.zeros(16000, dtype=np.float32)))

        def empty(self):
            return len(self._items) == 0

        @property
        def front(self):
            return self._items[0]

        def pop(self):
            self._items.pop(0)

    monkeypatch.setitem(sys.modules, "sherpa_onnx", SimpleNamespace(
        OfflineRecognizer=FakeRecognizer,
        VadModelConfig=FakeVadCfg,
        VoiceActivityDetector=FakeVad,
    ))

    session = inference.get_session("small")
    assert session.metadata()["engine"] == "sherpa_sensevoice"
    assert session.metadata()["device"] == "cpu"
    assert session.supports_prompt() is False
    assert FakeRecognizer.init_kwargs["num_threads"] == 4
    assert FakeRecognizer.init_kwargs["use_itn"] is True

    audio = np.zeros(16000 * 3, dtype=np.float32)
    segs = session.transcribe(audio, words=False)
    assert segs == [{"start": 1.0, "end": 2.0, "text": "合成中英测试 AI"}]
    assert len(decode_calls) == 1

    words = session.transcribe(audio, words=True)
    assert [w["text"] for w in words] == ["合成", "中英", "测试", "AI"]
    assert all(w["word"] is True for w in words)
    assert words[0]["start"] == 1.0 and words[-1]["end"] == 2.0


def test_sherpa_sensevoice_missing_model_fails_explicitly_without_silent_fallback(monkeypatch, tmp_path):
    monkeypatch.setattr(inference, "_session", None)
    monkeypatch.setattr(inference, "_session_key", None)
    monkeypatch.setenv("ASR_BACKEND", "sherpa_sensevoice")
    monkeypatch.setenv("ASR_SENSEVOICE_MODEL", str(tmp_path / "does-not-exist"))
    monkeypatch.setitem(sys.modules, "sherpa_onnx", SimpleNamespace())
    with pytest.raises(RuntimeError, match="SenseVoice model directory not found"):
        SenseVoiceEngine(cpu_threads=4)
