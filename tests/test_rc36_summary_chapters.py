"""Unit tests for v0.1.0-rc.36 high-density summary prompt, native chapters, and quote tolerance."""

from __future__ import annotations

import json
from types import SimpleNamespace

from iptv_pilot.llm.providers import OpenAICompatibleProvider
from iptv_pilot.llm.traceable import (
    _quote_matches_source,
    cached_note,
    final_summary,
    grounded,
    identify,
    normalize_chapters,
    topic_chapters,
)


def _sample_segments() -> list[dict]:
    return identify([
        {"start": 40.0, "end": 55.0, "text": "夫妻两人面临多位老人高龄照护难题，决定推行抱团养老计划。"},
        {"start": 800.0, "end": 820.0, "text": "设计师勘测205平方米二层老别墅，室内外落差约60公分。"},
        {"start": 2116.0, "end": 2135.0, "text": "外挂静音电梯上下运行噪音不高于45分贝，全屋卫生间增至4间。"},
        {"start": 4661.0, "end": 4675.0, "text": "工程历时半年竣工，总计花费150万元。"},
    ])


def test_quote_matches_source_tolerates_punctuation_and_spaces_but_blocks_fabrication():
    src = "2026年，全国基本医保参保人数达 13.31 亿人！"
    assert _quote_matches_source("2026年，全国基本医保参保人数达 13.31 亿人！", src)
    assert _quote_matches_source("2026年全国基本医保参保人数达13.31亿人", src)
    assert _quote_matches_source("基本医保参保人数达13.31亿人。", src)
    # Must strictly reject altered numbers or hallucinated words.
    assert not _quote_matches_source("2026年全国基本医保参保人数达14.31亿人", src)
    assert not _quote_matches_source("完全不存在的句子", src)
    assert not _quote_matches_source("！", src)


def test_summarize_grounded_maps_both_evidence_and_chapters_compact_indices(monkeypatch):
    segments = _sample_segments()
    captured: dict = {}

    class _FakeCompletions:
        def create(self, **kwargs):
            captured["system"] = kwargs["messages"][0]["content"]
            captured["user"] = kwargs["messages"][1]["content"]
            body = {
                "summary_text": "本期节目聚焦独生子女家庭抱团养老改造，设计师对205平方米老别墅实施适老化改造，总花费150万元。",
                "key_points": [
                    "夫妻推行抱团养老并改造205平米老别墅。",
                    "加装低于45分贝静音电梯并扩至4间卫生间，总花费150万元。",
                ],
                "chapters": [
                    {"title": "静音电梯与4卫改造", "summary": "外挂静音电梯解决垂直交通。", "segment_id": 2},
                    {"title": "抱团养老背景与痛点", "summary": "多位高龄老人照护难题催生改造。", "segment_id": 0},
                    {"title": "抱团养老背景与痛点", "summary": "重复标题应被去重。", "segment_id": 1},
                ],
                "evidence": [
                    {"point_index": 0, "segment_id": 0, "quote": "决定推行抱团养老计划"},
                    {"point_index": 0, "segment_id": 1, "quote": "勘测205平方米二层老别墅 室内外落差约60公分"},
                    {"point_index": 1, "segment_id": 2, "quote": "运行噪音不高于45分贝，全屋卫生间增至4间"},
                    {"point_index": 1, "segment_id": 3, "quote": "总计花费150万元"},
                ],
                "entities": ["抱团养老", "适老化改造"],
                "follow_up": "",
            }
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(body, ensure_ascii=False)))],
                usage=SimpleNamespace(
                    prompt_tokens=1200,
                    completion_tokens=400,
                    total_tokens=1600,
                    prompt_tokens_details={"cached_tokens": 0},
                    completion_tokens_details={"reasoning_tokens": 0},
                ),
            )

    provider = OpenAICompatibleProvider("test-key", "http://localhost:8000/v1", "test-model", reasoning_effort="medium")
    monkeypatch.setattr(provider.client.chat, "completions", _FakeCompletions())

    res = grounded(provider, segments)
    assert "chapters" in captured["system"]
    assert "3-8 条" in captured["system"]
    assert "自我介绍" in captured["system"]
    assert res["unlocated_points"] == []
    # Punctuation-normalized quote on segment 1 must match!
    assert len(res["evidence"]) == 4
    # Native chapters must be mapped, deduplicated, and sorted chronologically (40.0 before 2116.0).
    assert [c["title"] for c in res["chapters"]] == ["抱团养老背景与痛点", "静音电梯与4卫改造"]
    assert [c["start"] for c in res["chapters"]] == [40.0, 2116.0]
    assert res["chapters"][0]["summary"] == "多位高龄老人照护难题催生改造。"
    assert res["follow_up"] == ""


def test_topic_chapters_fallback_deduplicates_by_point_index():
    segments = _sample_segments()
    summary = {
        "key_points": [
            "要点A：背景与痛点说明",
            "要点B：最终造价与验收",
        ],
        "evidence": [
            {"point_index": 0, "segment_id": segments[0]["id"], "quote": "抱团养老", "start": 40.0, "end": 55.0, "part_id": "main", "media_start": 40.0, "media_end": 55.0},
            {"point_index": 0, "segment_id": segments[1]["id"], "quote": "205平方米", "start": 800.0, "end": 820.0, "part_id": "main", "media_start": 800.0, "media_end": 820.0},
            {"point_index": 1, "segment_id": segments[2]["id"], "quote": "45分贝", "start": 2116.0, "end": 2135.0, "part_id": "main", "media_start": 2116.0, "media_end": 2135.0},
            {"point_index": 1, "segment_id": segments[3]["id"], "quote": "150万元", "start": 4661.0, "end": 4675.0, "part_id": "main", "media_start": 4661.0, "media_end": 4675.0},
        ],
    }
    chapters = topic_chapters(summary, segments)
    assert len(chapters) == 2
    assert [c["title"] for c in chapters] == ["要点A：背景与痛点说明", "要点B：最终造价与验收"]
    assert [c["start"] for c in chapters] == [40.0, 2116.0]


def test_final_summary_preserves_native_chapters_and_uses_v2_cache(monkeypatch):
    segments = _sample_segments()

    class _FakeNotesCol:
        def __init__(self):
            self.rows = {}

        def find_one(self, query):
            return self.rows.get(query.get("_id"))

        def update_one(self, query, update, upsert=False):
            key = query.get("_id")
            if key not in self.rows and upsert:
                self.rows[key] = dict(update.get("$setOnInsert") or {})

    class _FakeDB:
        def __init__(self):
            self.analysis_notes = _FakeNotesCol()
            self.screen_text_tracks = None

    class _FakeProvider:
        def __init__(self):
            self.last_usage = None
            self.calls = 0

        def summarize_grounded(self, payload):
            self.calls += 1
            self.last_usage = {
                "calls": 1,
                "prompt_tokens": 500,
                "cached_prompt_tokens": 0,
                "uncached_prompt_tokens": 500,
                "completion_tokens": 200,
                "reasoning_tokens": 0,
                "total_tokens": 700,
            }
            s0, s2 = payload["segments"][0]["id"], payload["segments"][2]["id"]
            return {
                "summary_text": "这是一份高信息密度的单次摘要。",
                "key_points": ["要点一", "要点二"],
                "chapters": [
                    {"title": "短标题第一章", "summary": "第一章看点", "segment_id": s0},
                    {"title": "短标题第二章", "summary": "第二章看点", "segment_id": s2},
                ],
                "evidence": [
                    {"point_index": 0, "segment_id": s0, "quote": "抱团养老计划"},
                    {"point_index": 1, "segment_id": s2, "quote": "噪音不高于45分贝"},
                ],
                "entities": ["抱团养老"],
                "follow_up": "",
            }

    monkeypatch.setattr(
        "iptv_pilot.settings.load_llm",
        lambda _db=None: {"provider": "custom", "model": "test-model", "max_input_chars": 60000},
    )
    db = _FakeDB()
    provider = _FakeProvider()
    rec = {"_id": "rec-1", "duration_sec": 4800, "partial": False}
    tr = {"segments": segments, "full_text": " ".join(s["text"] for s in segments), "revision": 0}

    summary = final_summary(db, rec, tr, provider)
    assert provider.calls == 1
    assert [c["title"] for c in summary["chapters"]] == ["短标题第一章", "短标题第二章"]
    assert summary["chapters"][0]["summary"] == "第一章看点"
    assert summary["llm_usage"]["calls"] == 1
    # Verify cached_note returns the cached entry on repeat call without re-invoking provider.
    note = cached_note(db, rec, segments, provider)
    assert note is not None
    assert provider.calls == 1
    # Verify normalize_chapters ignores unknown segment ids.
    known = {s["id"]: s for s in segments}
    assert normalize_chapters([{"title": "无效", "segment_id": "missing"}], known) == []
