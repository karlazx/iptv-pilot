"""Tests for the generic screen_text_tracks (v1) summary contract and aux_pending_until deferral."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
from bson import ObjectId
from openai import OpenAI

from iptv_pilot.llm import main as llm_main
from iptv_pilot.llm import providers, traceable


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


def _make_db(track_doc: dict | None = None):
    return SimpleNamespace(
        analysis_notes=_FakeCol(),
        screen_text_tracks=_FakeCol([track_doc] if track_doc is not None else []),
    )


def test_absent_or_empty_screen_text_keeps_legacy_cache_key_byte_for_byte(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "custom")
    monkeypatch.setenv("LLM_MODEL", "synthetic-model")
    rec_id = ObjectId()
    recording = {"_id": rec_id}
    segments = traceable.identify([{"start": 10.0, "end": 25.0, "text": "Synthetic broadcast text"}])
    expected_digest = hashlib.sha256(
        json.dumps(
            [[(s["id"], s["text"]) for s in segments], "custom", "synthetic-model", "evidence-v1"],
            ensure_ascii=False,
        ).encode()
    ).hexdigest()
    expected_id = f"{rec_id}:{expected_digest}"

    db = _make_db(track_doc=None)
    db.analysis_notes.rows.append({
        "_id": expected_id,
        "summary_text": "Cached summary",
        "key_points": ["Cached point"],
        "entities": [],
        "follow_up": "",
        "evidence": [],
        "unlocated_points": [0],
    })

    calls = []

    class RecordingProvider(providers.MockProvider):
        def summarize_grounded(self, payload):
            calls.append(payload)
            return super().summarize_grounded(payload)

    result = traceable.final_summary(
        db,
        recording,
        {"segments": segments, "full_text": "Synthetic broadcast text", "revision": 0},
        RecordingProvider(),
    )
    assert result["summary_text"] == "Cached summary"
    assert calls == []


def test_unsupported_schema_version_and_shadow_mode_are_ignored(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    rec_id = ObjectId()
    bad_version_db = _make_db({
        "_id": rec_id,
        "schema_version": 2,
        "state": "done",
        "spans": [{"start": 0.0, "end": 10.0, "text": "Ignored Future Schema"}],
    })
    assert traceable.load_screen_text_track(bad_version_db, rec_id) == []

    shadow_db = _make_db({
        "_id": rec_id,
        "schema_version": 1,
        "state": "done",
        "summary_hints_enabled": False,
        "spans": [{"start": 0.0, "end": 10.0, "text": "Shadow Mode Only"}],
    })
    assert traceable.load_screen_text_track(shadow_db, rec_id) == []

    failed_db = _make_db({
        "_id": rec_id,
        "schema_version": 1,
        "state": "failed",
        "spans": [{"start": 0.0, "end": 10.0, "text": "Failed Track"}],
    })
    assert traceable.load_screen_text_track(failed_db, rec_id) == []


def test_screen_texts_sanitized_bounded_and_enforces_strict_prompt_and_evidence(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "custom")
    monkeypatch.setenv("LLM_MODEL", "synthetic-model")
    monkeypatch.setenv("LLM_API_KEY", "synthetic-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://llm.example/v1")

    rec_id = ObjectId()
    recording = {"_id": rec_id}
    seg_text = "专家介绍国产大飞机项目最新测试进展。"
    segments = traceable.identify([{"start": 10.0, "end": 30.0, "text": seg_text}])
    sid = segments[0]["id"]

    db = _make_db({
        "_id": rec_id,
        "schema_version": 1,
        "state": "done",
        "spans": [
            {"start": 12.0, "end": 22.0, "text": "  <script>C919 总设计师</script>\n\t "},
            {"start": 15.0, "end": 25.0, "text": "C919 总设计师"},
            {"start": 500.0, "end": 520.0, "text": "Out of window headline"},
        ],
    })

    captured_requests = []

    def respond(request):
        body = json.loads(request.content)
        captured_requests.append(body)
        content = {
            "summary_text": "摘要介绍 C919 项目测试进展。",
            "key_points": ["C919 项目完成新阶段测试"],
            "entities": ["C919"],
            "follow_up": "",
            "evidence": [
                {"point_index": 0, "segment_id": sid, "quote": "国产大飞机项目最新测试进展"},
                # Must be rejected because quote only appears in screen_texts, not in segment text.
                {"point_index": 0, "segment_id": sid, "quote": "C919 总设计师"},
            ],
        }
        return httpx.Response(200, json={
            "id": "synthetic",
            "object": "chat.completion",
            "created": 0,
            "model": "synthetic-model",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": json.dumps(content, ensure_ascii=False)}, "finish_reason": "stop"}],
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
            {"segments": segments, "full_text": seg_text, "revision": 1},
            provider,
        )
    finally:
        for instance in clients:
            instance.close()

    assert len(captured_requests) == 1
    sys_prompt = captured_requests[0]["messages"][0]["content"]
    user_payload = json.loads(captured_requests[0]["messages"][1]["content"])

    assert "严禁引入 segments 中没有提及的新事实" in sys_prompt
    assert "不可信辅助参考" in sys_prompt
    assert "screen_texts" in user_payload
    assert all("<" not in item and ">" not in item for item in user_payload["screen_texts"])
    assert "Out of window headline" not in user_payload["screen_texts"]
    # Evidence strictly validates against verbatim segments only.
    assert len(result["evidence"]) == 1
    assert result["evidence"][0]["quote"] == "国产大飞机项目最新测试进展"


def test_llm_run_once_query_defers_while_aux_pending_until_is_active(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    captured_queries = []

    class FakeRecordings:
        def find_one_and_update(self, query, update, **kwargs):
            captured_queries.append(query)
            return None

    class FakeSummaries:
        def find(self, *args, **kwargs):
            class _Cursor(list):
                def limit(self, _n):
                    return self

            return _Cursor()

    db = SimpleNamespace(
        recordings=FakeRecordings(),
        summaries=FakeSummaries(),
        settings=_FakeCol(),
    )
    monkeypatch.setattr("iptv_pilot.common.runtime.is_draining", lambda _db, _name: False)
    monkeypatch.setattr("iptv_pilot.llm.corrections.repair", lambda _db: None)
    monkeypatch.setattr("iptv_pilot.llm.live.preview_once", lambda _db, _factory: None)

    llm_main.run_once(db)
    assert len(captured_queries) == 1
    assert "aux_pending_until" in captured_queries[0]
    pending_clause = captured_queries[0]["aux_pending_until"]
    assert "$not" in pending_clause and "$gt" in pending_clause["$not"]
    assert isinstance(pending_clause["$not"]["$gt"], datetime)
    assert abs((datetime.now(UTC) - pending_clause["$not"]["$gt"]).total_seconds()) < 10
    # Sanity check datetime semantics: future > now is excluded, expired <= now is eligible.
    cutoff = pending_clause["$not"]["$gt"]
    assert (cutoff + timedelta(minutes=3)) > cutoff
    assert not ((cutoff - timedelta(seconds=1)) > cutoff)
