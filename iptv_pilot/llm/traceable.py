"""Ground summaries in source segments and cache unaffected notes."""

import hashlib
import json
import logging
import re
from datetime import UTC, datetime

logger = logging.getLogger(__name__)

SCREEN_TEXT_COLLECTION = "screen_text_tracks"
SCREEN_TEXT_SCHEMA_VERSION = 1
MAX_SCREEN_TEXT_ITEMS = 60
MAX_SCREEN_TEXT_CHARS = 2200
MAX_REDUCE_SCREEN_TEXT_ITEMS = 40
MAX_REDUCE_SCREEN_TEXT_CHARS = 1500
MAX_SCREEN_TEXT_ITEM_CHARS = 120
_SAFE_SCREEN_TEXT_RE = re.compile(r"[^\w\u3400-\u9fff\u3000-\u303f\uff00-\uffef\s.,:;!?/%+()\-—·•'\"，。：；！？（）《》“”‘’、]")
_QUOTE_NORM_RE = re.compile(r"[^\w\u3400-\u9fff]+")


def _normalize_quote_text(text: str) -> str:
    return _QUOTE_NORM_RE.sub("", text).replace("_", "").casefold()


def _quote_matches_source(quote: str, source_text: str) -> bool:
    cleaned = quote.strip()
    if not cleaned or len(cleaned) > 600:
        return False
    norm_quote = _normalize_quote_text(cleaned)
    if not norm_quote:
        return False
    if cleaned in source_text:
        return True
    if len(norm_quote) < 2:
        return False
    return norm_quote in _normalize_quote_text(source_text)


def normalize_chapters(raw_chapters, known: dict[str, dict]) -> list[dict]:
    """Validate and chronologically order LLM-native chapter anchors grounded in known segments."""
    if not isinstance(raw_chapters, list):
        return []
    chapters: list[dict] = []
    seen_titles: set[str] = set()
    seen_sids: set[str] = set()
    for item in raw_chapters:
        if not isinstance(item, dict):
            continue
        title = " ".join(str(item.get("title") or "").split()).strip()
        sid = item.get("segment_id")
        if not title or not isinstance(sid, str) or sid not in known:
            continue
        title_key = _normalize_quote_text(title) or title.casefold()
        if title_key in seen_titles or sid in seen_sids:
            continue
        seen_titles.add(title_key)
        seen_sids.add(sid)
        seg = known[sid]
        summary_line = " ".join(str(item.get("summary") or "").split()).strip()[:120]
        chapter = {
            "title": title[:80],
            **{k: seg[k] for k in ("start", "end", "part_id", "media_start", "media_end")},
            "segment_id": sid,
        }
        if summary_line:
            chapter["summary"] = summary_line
        chapters.append(chapter)
    chapters.sort(key=lambda c: (float(c["start"]), float(c["end"])))
    return chapters


def _sanitize_screen_text(raw) -> str:
    if not isinstance(raw, str):
        return ""
    cleaned = _SAFE_SCREEN_TEXT_RE.sub(" ", raw)
    cleaned = " ".join(cleaned.split()).strip()
    if len(cleaned) < 2:
        return ""
    return cleaned[:MAX_SCREEN_TEXT_ITEM_CHARS]


def load_screen_text_track(database, recording_id) -> list[dict]:
    """Load optional generic screen_text_tracks (schema_version=1) for a recording."""
    collection = getattr(database, SCREEN_TEXT_COLLECTION, None)
    if collection is None:
        return []
    doc = collection.find_one({"_id": recording_id})
    if not isinstance(doc, dict):
        return []
    version = doc.get("schema_version")
    if version != SCREEN_TEXT_SCHEMA_VERSION:
        logger.warning(
            "ignoring screen_text_tracks with unsupported schema_version=%r recording_id=%s",
            version,
            recording_id,
        )
        return []
    if doc.get("state") not in {"done", "partial"}:
        return []
    if doc.get("summary_hints_enabled", True) is False:
        return []
    spans = []
    for item in doc.get("spans") or []:
        if not isinstance(item, dict):
            continue
        text = _sanitize_screen_text(item.get("text"))
        if not text:
            continue
        try:
            start = float(item.get("start", 0.0))
            end = float(item.get("end", start))
        except (TypeError, ValueError):
            continue
        spans.append({"start": start, "end": max(start, end), "text": text})
    return spans


def window_screen_texts(spans: list[dict], segments: list[dict]) -> list[str]:
    """Select deduplicated, uniformly bounded screen texts overlapping a segment window."""
    if not spans or not segments:
        return []
    win_start = min(float(s.get("start", 0.0)) for s in segments) - 5.0
    win_end = max(float(s.get("end", s.get("start", 0.0))) for s in segments) + 5.0
    unique: list[str] = []
    seen: set[str] = set()
    for span in spans:
        if span["end"] < win_start or span["start"] > win_end:
            continue
        text = span["text"]
        norm = text.casefold()
        if norm in seen:
            continue
        seen.add(norm)
        unique.append(text)
    if len(unique) > MAX_SCREEN_TEXT_ITEMS:
        step = len(unique) / MAX_SCREEN_TEXT_ITEMS
        unique = [unique[int(i * step)] for i in range(MAX_SCREEN_TEXT_ITEMS)]
    selected: list[str] = []
    used_chars = 0
    for text in unique:
        if used_chars + len(text) > MAX_SCREEN_TEXT_CHARS:
            break
        selected.append(text)
        used_chars += len(text)
    return selected


def select_screen_texts_for_segments(
    spans: list[dict],
    segments: list[dict],
    *,
    max_items: int = MAX_REDUCE_SCREEN_TEXT_ITEMS,
    max_chars: int = MAX_REDUCE_SCREEN_TEXT_CHARS,
) -> list[str]:
    """Select screen texts directly overlapping each evidence segment via round-robin sampling.

    Used during multi-window reduction so late-program evidence keeps its matching
    screen_texts instead of being crowded out by early-program captions.
    """
    if not spans or not segments:
        return []
    raw_intervals = sorted(
        (
            float(s.get("start", 0.0)) - 5.0,
            max(float(s.get("start", 0.0)), float(s.get("end", s.get("start", 0.0)))) + 5.0,
        )
        for s in segments
    )
    intervals: list[tuple[float, float]] = []
    for iv_start, iv_end in raw_intervals:
        if intervals and iv_start <= intervals[-1][1]:
            intervals[-1] = (intervals[-1][0], max(intervals[-1][1], iv_end))
        else:
            intervals.append((iv_start, iv_end))

    buckets: list[list[str]] = []
    for iv_start, iv_end in intervals:
        bucket: list[str] = []
        bucket_seen: set[str] = set()
        for span in spans:
            if span["end"] < iv_start or span["start"] > iv_end:
                continue
            text = span["text"]
            norm = text.casefold()
            if norm in bucket_seen:
                continue
            bucket_seen.add(norm)
            bucket.append(text)
        if bucket:
            buckets.append(bucket)

    selected: list[str] = []
    seen: set[str] = set()
    used_chars = 0
    cursor = 0
    while buckets and len(selected) < max_items:
        progressed = False
        for bucket in buckets:
            if cursor >= len(bucket):
                continue
            progressed = True
            text = bucket[cursor]
            norm = text.casefold()
            if norm in seen:
                continue
            if len(selected) >= max_items or used_chars + len(text) > max_chars:
                return selected
            seen.add(norm)
            selected.append(text)
            used_chars += len(text)
        if not progressed:
            break
        cursor += 1
    return selected


def identify(segments):
    result = []
    for segment in segments:
        s = dict(segment)
        signature = [s.get("part_id", "main"), round(s["start"], 4), round(s["end"], 4), s.get("original_text", s["text"])]
        s.setdefault("id", hashlib.sha256(json.dumps(signature, ensure_ascii=False).encode()).hexdigest()[:20])
        s.setdefault("part_id", "main")
        s.setdefault("media_start", s["start"])
        s.setdefault("media_end", s["end"])
        result.append(s)
    return result


def setup(database):
    database.analysis_notes.create_index("created_at", expireAfterSeconds=7776000)
    database.transcript_edits.create_index([("recording_id", 1), ("created_at", -1)])
    database.source_recording_events.create_index("created_at", expireAfterSeconds=7776000)


def grounded(provider, segments, notes=None, *, screen_texts=None):
    segments = identify(segments)
    payload = {"segments": [{"id": s["id"], "text": s["text"]} for s in segments]}
    if notes:
        payload["notes"] = [
            {k: n[k] for k in ("summary_text", "key_points", "entities", "chapters") if k in n}
            for n in notes
        ]
    if screen_texts:
        payload["screen_texts"] = list(screen_texts)
    raw = provider.summarize_grounded(payload) if hasattr(provider, "summarize_grounded") else provider.summarize(json.dumps(payload, ensure_ascii=False))
    result = {k: raw[k] for k in ("summary_text", "key_points", "entities", "follow_up")}
    known = {s["id"]: s for s in segments}
    evidence, seen = [], set()
    for item in raw.get("evidence") or []:
        if not isinstance(item, dict):
            continue
        index, sid, quote = item.get("point_index"), item.get("segment_id"), item.get("quote")
        if type(index) is not int or not isinstance(sid, str) or not 0 <= index < len(result["key_points"]) or sid not in known:
            continue
        s = known[sid]
        if not isinstance(quote, str) or not _quote_matches_source(quote, s.get("source_text", s["text"])):
            continue
        if (index, sid) in seen or sum(e["point_index"] == index for e in evidence) >= 3:
            continue
        seen.add((index, sid))
        evidence.append({"point_index": index, "segment_id": sid, "quote": quote.strip(), **{k: s[k] for k in ("start", "end", "part_id", "media_start", "media_end")}})
    result["evidence"] = evidence
    result["unlocated_points"] = [i for i in range(len(result["key_points"])) if not any(e["point_index"] == i for e in evidence)]
    native_chapters = normalize_chapters(raw.get("chapters"), known)
    if native_chapters:
        result["chapters"] = native_chapters
    return result


def cached_note(database, recording, segments, provider, *, screen_texts=None):
    from iptv_pilot.settings import load_llm

    segments = identify(segments)
    llm = load_llm(database)
    configuration = [[(s["id"], s["text"]) for s in segments], llm["provider"], llm["model"], "evidence-v1"]
    # Keep existing cache identities when optional settings or screen texts are not used.
    if effort := getattr(provider, "reasoning_effort", None):
        configuration.append({"reasoning_effort": effort})
    if screen_texts:
        configuration.append({"screen_texts": list(screen_texts)})
    digest = hashlib.sha256(json.dumps(configuration, ensure_ascii=False).encode()).hexdigest()
    identity = f"{recording['_id']}:{digest}"
    saved = database.analysis_notes.find_one({"_id": identity})
    if saved:
        return saved
    note = {"_id": identity, "recording_id": recording["_id"], "source_ids": [s["id"] for s in segments], **grounded(provider, segments, screen_texts=screen_texts), "created_at": datetime.now(UTC)}
    database.analysis_notes.update_one({"_id": identity}, {"$setOnInsert": note}, upsert=True)
    return database.analysis_notes.find_one({"_id": identity})


def _empty_usage() -> dict[str, int]:
    return {
        "calls": 0,
        "prompt_tokens": 0,
        "cached_prompt_tokens": 0,
        "uncached_prompt_tokens": 0,
        "completion_tokens": 0,
        "reasoning_tokens": 0,
        "total_tokens": 0,
    }


def _record_usage(totals: dict[str, int], provider) -> None:
    usage = getattr(provider, "last_usage", None)
    if not isinstance(usage, dict) or not usage:
        return
    for key in totals:
        totals[key] += int(usage.get(key) or 0)
    provider.last_usage = None


def groups(segments, budget):
    pending, size = [], 0
    for segment in segments:
        text = segment["text"]
        # Measure actual compact line length: "<index>|<text>\n".
        line_overhead = len(str(len(pending))) + 2
        width = len(text) + line_overhead
        if pending and size + width > budget:
            yield pending
            pending, size = [], 0
            line_overhead = 3
            width = len(text) + line_overhead
        if width > budget:
            step = max(1, budget - 8)
            for offset in range(0, len(text), step):
                yield [{**segment, "text": text[offset:offset + step]}]
            continue
        pending.append(segment)
        size += width
    if pending:
        yield pending


def final_summary(database, recording, transcript, provider):
    from iptv_pilot.settings import load_llm

    segments = identify(transcript.get("segments") or [{"start": 0, "end": recording.get("duration_sec", 0), "text": transcript["full_text"]}])
    budget = max(2000, int(load_llm(database)["max_input_chars"]))
    group_budget = budget - 3000 if budget >= 6000 else max(1000, budget // 2)
    track_spans = load_screen_text_track(database, recording["_id"])
    usage_totals = _empty_usage()
    notes = []
    windows_with_hints = 0
    total_hints = 0
    for group in groups(segments, group_budget):
        hints = window_screen_texts(track_spans, group) if track_spans else []
        if hints:
            windows_with_hints += 1
            total_hints += len(hints)
        if hasattr(provider, "last_usage"):
            provider.last_usage = None
        notes.append(cached_note(database, recording, group, provider, screen_texts=hints or None))
        _record_usage(usage_totals, provider)
    if windows_with_hints:
        logger.info(
            "summary_screen_texts recording_id=%s windows=%d hints=%d",
            recording["_id"],
            windows_with_hints,
            total_hints,
        )
    known = {s["id"]: s for s in segments}

    def sources(part):
        quotes = {}
        for note in part:
            for evidence in note.get("evidence", []):
                quotes.setdefault(evidence["segment_id"], set()).add(evidence["quote"])
            for chapter in note.get("chapters", []):
                sid = chapter.get("segment_id")
                if sid in known and sid not in quotes:
                    quotes[sid] = {known[sid]["text"][:200]}
        # Quotes bound the context size while validation still uses the actual
        # canonical paragraph, never a synthetic concatenation of excerpts.
        return [{**known[sid], "text": "\n".join(sorted(texts)), "source_text": known[sid]["text"]}
                for sid, texts in quotes.items() if sid in known]

    while len(notes) > 1:
        batches, pending, size = [], [], 0
        for note in notes:
            width = len(json.dumps(note, default=str, ensure_ascii=False)) + sum(len(s["text"]) + 16 for s in sources([note]))
            if pending and size + width > budget:
                batches.append(pending)
                pending, size = [], 0
            pending.append(note)
            size += width
        if pending:
            batches.append(pending)
        if len(batches) == len(notes):
            raise RuntimeError("evidence input exceeds budget; increase LLM_MAX_INPUT_CHARS")
        reduced_notes = []
        for batch in batches:
            batch_sources = sources(batch)
            reduce_hints = select_screen_texts_for_segments(track_spans, batch_sources) if track_spans else []
            if hasattr(provider, "last_usage"):
                provider.last_usage = None
            reduced_notes.append({
                **grounded(provider, batch_sources, batch, screen_texts=reduce_hints or None),
                "source_ids": [s["id"] for s in batch_sources],
            })
            _record_usage(usage_totals, provider)
        notes = reduced_notes
    result = {k: v for k, v in notes[0].items() if k not in {"_id", "recording_id", "source_ids", "created_at"}}
    if not result.get("chapters"):
        result["chapters"] = topic_chapters(result, segments)
    result["transcript_revision"] = transcript.get("revision", 0)
    result["incomplete"] = bool(recording.get("partial"))
    if usage_totals["calls"] > 0:
        result["llm_usage"] = usage_totals
    if result["incomplete"]:
        result["summary_text"] = "【录制不完整，仅依据保留内容】"+result["summary_text"]
    return result


def topic_chapters(summary, segments):
    """Fallback topic navigation anchors (deduplicated per point_index), never invented boundary times."""
    chapters, seen_points, seen_sids = [], set(), set()
    for evidence in sorted(summary.get("evidence", []), key=lambda e: e["start"]):
        pidx = evidence.get("point_index")
        sid = evidence["segment_id"]
        if pidx in seen_points or sid in seen_sids:
            continue
        if not isinstance(pidx, int) or not 0 <= pidx < len(summary.get("key_points") or []):
            continue
        seen_points.add(pidx)
        seen_sids.add(sid)
        title = str(summary["key_points"][pidx])
        chapters.append({"title": title[:80], **{k: evidence[k] for k in (
            "segment_id", "start", "end", "part_id", "media_start", "media_end")}})
    return chapters
