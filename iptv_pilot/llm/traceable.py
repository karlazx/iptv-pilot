"""Ground summaries in source segments and cache unaffected notes."""

import hashlib
import json
import logging
import re
from datetime import UTC, datetime

logger = logging.getLogger(__name__)

SCREEN_TEXT_COLLECTION = "screen_text_tracks"
SCREEN_TEXT_SCHEMA_VERSION = 1
MAX_SCREEN_TEXT_ITEMS = 25
MAX_SCREEN_TEXT_CHARS = 900
MAX_SCREEN_TEXT_ITEM_CHARS = 120
_SAFE_SCREEN_TEXT_RE = re.compile(r"[^\w\u3400-\u9fff\u3000-\u303f\uff00-\uffef\s.,:;!?/%+()\-—·•'\"，。：；！？（）《》“”‘’、]")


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
    """Select deduplicated, bounded screen texts overlapping a segment window."""
    if not spans or not segments:
        return []
    win_start = min(float(s.get("start", 0.0)) for s in segments) - 5.0
    win_end = max(float(s.get("end", s.get("start", 0.0))) for s in segments) + 5.0
    selected: list[str] = []
    seen: set[str] = set()
    used_chars = 0
    for span in spans:
        if span["end"] < win_start or span["start"] > win_end:
            continue
        text = span["text"]
        norm = text.casefold()
        if norm in seen:
            continue
        if len(selected) >= MAX_SCREEN_TEXT_ITEMS or used_chars + len(text) > MAX_SCREEN_TEXT_CHARS:
            break
        seen.add(norm)
        selected.append(text)
        used_chars += len(text)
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
        payload["notes"] = [{k: n[k] for k in ("summary_text", "key_points", "entities")} for n in notes]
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
        if not isinstance(quote, str) or not 0 < len(quote.strip()) <= 600 or quote.strip() not in s.get("source_text", s["text"]):
            continue
        if (index, sid) in seen or sum(e["point_index"] == index for e in evidence) >= 3:
            continue
        seen.add((index, sid))
        evidence.append({"point_index": index, "segment_id": sid, "quote": quote.strip(), **{k: s[k] for k in ("start", "end", "part_id", "media_start", "media_end")}})
    result["evidence"] = evidence
    result["unlocated_points"] = [i for i in range(len(result["key_points"])) if not any(e["point_index"] == i for e in evidence)]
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


def groups(segments, budget):
    pending, size, bucket = [], 0, None
    for segment in segments:
        current, width = int(segment["start"]//300), len(segment["text"])+200
        if pending and (current != bucket or size+width > budget):
            yield pending
            pending, size = [], 0
        if width > budget:
            for offset in range(0, len(segment["text"]), budget-200):
                yield [{**segment, "text": segment["text"][offset:offset+budget-200]}]
            continue
        pending.append(segment)
        size += width
        bucket = current
    if pending:
        yield pending


def final_summary(database, recording, transcript, provider):
    from iptv_pilot.settings import load_llm

    segments = identify(transcript.get("segments") or [{"start": 0, "end": recording.get("duration_sec", 0), "text": transcript["full_text"]}])
    budget = max(2000, int(load_llm(database)["max_input_chars"]))
    track_spans = load_screen_text_track(database, recording["_id"])
    notes = []
    windows_with_hints = 0
    total_hints = 0
    for group in groups(segments, budget//2):
        hints = window_screen_texts(track_spans, group) if track_spans else []
        if hints:
            windows_with_hints += 1
            total_hints += len(hints)
        notes.append(cached_note(database, recording, group, provider, screen_texts=hints or None))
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
        # Quotes bound the context size while validation still uses the actual
        # canonical paragraph, never a synthetic concatenation of excerpts.
        return [{**known[sid], "text": "\n".join(sorted(texts)), "source_text": known[sid]["text"]}
                for sid, texts in quotes.items() if sid in known]

    while len(notes) > 1:
        batches, pending, size = [], [], 0
        for note in notes:
            width = len(json.dumps(note, default=str, ensure_ascii=False))+sum(len(s["text"])+200 for s in sources([note]))
            if pending and size+width > budget:
                batches.append(pending)
                pending, size = [], 0
            pending.append(note)
            size += width
        if pending:
            batches.append(pending)
        if len(batches) == len(notes):
            raise RuntimeError("evidence input exceeds budget; increase LLM_MAX_INPUT_CHARS")
        notes = [{**grounded(provider, sources(batch), batch), "source_ids": [s["id"] for s in sources(batch)]} for batch in batches]
    result = {k: v for k, v in notes[0].items() if k not in {"_id", "recording_id", "source_ids", "created_at"}}
    result["chapters"] = topic_chapters(result, segments)
    result["transcript_revision"] = transcript.get("revision", 0)
    result["incomplete"] = bool(recording.get("partial"))
    if result["incomplete"]:
        result["summary_text"] = "【录制不完整，仅依据保留内容】"+result["summary_text"]
    return result


def topic_chapters(summary, segments):
    """Topic navigation anchors, never invented editorial boundary times."""
    chapters, seen = [], set()
    for evidence in sorted(summary.get("evidence", []), key=lambda e: e["start"]):
        sid = evidence["segment_id"]
        if sid in seen:
            continue
        seen.add(sid)
        title = str(summary["key_points"][evidence["point_index"]])
        chapters.append({"title": title[:80], **{k: evidence[k] for k in (
            "segment_id", "start", "end", "part_id", "media_start", "media_end")}})
    return chapters
