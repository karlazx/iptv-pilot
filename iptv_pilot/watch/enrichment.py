"""Short-delay enrichment pipeline for watch hits (runs inside ``background``).

A live hit at t=0 is almost context-free: the sentence around it is still
streaming and screenshots render asynchronously.  This worker waits until each
event's ``enrichment.ready_at`` (45–90s after the hit, hard-capped so alerts are
never starved), then:

1. aggregates the full transcripts around the hit into ``context_text``
   (the original ``text`` stays 100% backward compatible);
2. runs one tiny LLM triage call (~500 prompt tokens) that filters ad/homophone
   noise and extracts a headline + 2–3 brief points — fail-open: a mock,
   missing, timed-out or malformed LLM falls back to a context excerpt instead
   of dropping the alert;
3. refunds the daily email quota for filtered noise via ``delivery.finish``;
4. optionally escalates to a full-program catchup recording per the rule's
   ``auto_catchup`` policy.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from bson import ObjectId

from iptv_pilot.watch import _as_utc, delivery, enrichment_deadline
from iptv_pilot.watch import enabled as watch_enabled
from iptv_pilot.watch.escalation import escalate_event

logger = logging.getLogger(__name__)

CONTEXT_SECONDS = 60
CONTEXT_MAX = 90
LEASE = timedelta(minutes=5)
MAX_CONTEXT_CHARS = 4000


def setup(database):
    database.watch_events.create_index([("enrichment.state", 1), ("enrichment.ready_at", 1)])


def context_window(event) -> tuple[datetime, datetime]:
    first_at = _as_utc(event["first_at"])
    pre = min(max(int(event.get("pre_seconds") or 0), CONTEXT_SECONDS), CONTEXT_MAX)
    post = min(max(int(event.get("post_seconds") or 0), CONTEXT_SECONDS), CONTEXT_MAX)
    return first_at - timedelta(seconds=pre), first_at + timedelta(seconds=post)


def collect_context(database, event, *, now: datetime | None = None):
    """Aggregate transcripts around the hit into ``[{start, end, text}]`` (UTC-aware)."""
    lower, upper = context_window(event)
    collected = []
    if event.get("source") == "independent":
        rows = database.watch_segments.find({
            "channel_id": event["channel_id"], "epoch": event["epoch"], "asr_state": "done",
            "start_at": {"$lte": upper}, "end_at": {"$gte": lower},
        })
        for row in rows:
            origin = _as_utc(row["start_at"]) - timedelta(seconds=row.get("media_start") or 0)
            for segment in row.get("segments") or []:
                start = origin + timedelta(seconds=float(segment.get("start") or 0))
                end = origin + timedelta(seconds=float(segment.get("end") or 0))
                text = str(segment.get("text") or "").strip()
                if text and end > lower and start < upper:
                    collected.append({"start": start, "end": end, "text": text})
    else:
        recording = database.recordings.find_one({"_id": event.get("recording_id")})
        capture = recording and (recording.get("timeline_origin") or recording.get("capture_started_at"))
        if capture is not None:
            capture = _as_utc(capture)
            rows = database.live_chunks.find({
                "recording_id": event["recording_id"], "epoch": event["epoch"],
                "lane": "draft", "state": "done",
            }).sort("seq", 1)
            for row in rows:
                for segment in row.get("segments") or []:
                    # Draft chunk segments are already absolute capture seconds.
                    start = capture + timedelta(seconds=float(segment.get("start") or 0))
                    end = capture + timedelta(seconds=float(segment.get("end") or 0))
                    text = str(segment.get("text") or "").strip()
                    if text and end > lower and start < upper:
                        collected.append({"start": start, "end": end, "text": text})
    collected.sort(key=lambda item: (item["start"], item["end"]))
    merged, seen = [], set()
    for item in collected:
        key = (item["start"], item["end"], item["text"])
        if key in seen:
            continue
        seen.add(key)
        merged.append(item)
    return merged, lower, upper


def context_paragraphs(segments):
    paragraphs = []
    size = 0
    for item in segments:
        text = item["text"].strip()
        if not text:
            continue
        if size + len(text) > MAX_CONTEXT_CHARS:
            break
        size += len(text)
        if (paragraphs and (item["start"] - paragraphs[-1]["end"]).total_seconds() <= 2
                and len(paragraphs[-1]["text"]) < 100
                and not paragraphs[-1]["text"].endswith(("。", "！", "？", "!", "?"))):
            prior = paragraphs[-1]
            space = " " if prior["text"][-1:].isascii() and text[:1].isascii() else ""
            prior["text"] += space + text
            prior["end"] = max(prior["end"], item["end"])
        else:
            paragraphs.append(dict(item, text=text))
    return paragraphs


def join_context(segments) -> str:
    return "\n".join(f"[{p['start'].isoformat()}] {p['text']}" for p in context_paragraphs(segments))


def _triage_rules(database, event) -> list[dict]:
    ids = event.get("rule_ids") or []
    return list(database.watch_rules.find({"_id": {"$in": [ObjectId(key) for key in ids]}}))


def build_triage_prompt(event, context_text):
    program = (event.get("epg_program") or {}).get("title") or ""
    return {
        "term": event.get("term"),
        "program": program,
        "channel_id": event.get("channel_id"),
        "hit_quote": str(event.get("text") or "")[:400],
        "context": context_text[:MAX_CONTEXT_CHARS],
    }


def parse_triage(value) -> dict | None:
    """Strict shape check for the LLM verdict; anything else is a fallback."""
    if not isinstance(value, dict) or not isinstance(value.get("is_relevant"), bool):
        return None
    points = value.get("brief_points")
    if points is not None and (not isinstance(points, list) or len(points) > 5
                               or not all(isinstance(point, str) for point in points)):
        return None
    headline = value.get("headline")
    if headline is not None and not isinstance(headline, str):
        return None
    reason = value.get("reason")
    return {
        "is_relevant": value["is_relevant"],
        "headline": str(headline or "").strip()[:200],
        "brief_points": [str(point).strip()[:300] for point in (points or []) if str(point).strip()][:3],
        "reason": str(reason or "").strip()[:200],
        "category": str(value.get("category") or "").strip()[:60],
    }


def triage_event(database, event, context_text, rules):
    """One lightweight LLM call; never raises. Returns (triage dict, rules list)."""
    from iptv_pilot.llm import providers

    llm_rules = [rule for rule in rules if rule.get("llm_triage", True)]
    base = {"state": "fallback", "headline": "", "brief_points": [], "reason": "", "category": ""}
    if not llm_rules:
        base["state"] = "disabled"
        base["is_relevant"] = True
        return base, llm_rules
    try:
        provider = providers.create_provider(database)
        value = provider.complete_json(
            "你是直播内容关注的误报过滤与快讯编辑。输入含命中词、所属节目、命中原文与前后完整语境。"
            "只输出严格 JSON：{\"is_relevant\": bool, \"reason\": str, \"headline\": str, "
            "\"brief_points\": [str, ...最多3条], \"category\": str}。"
            "is_relevant=false 当且仅当命中内容是广告、赞助商口播、纯同音误报或与关注词语义完全无关的顺带提及；"
            "拿不准时一律 true（宁可多发不可漏报）。headline 为一句话事件标题，brief_points 摘录语境中的关键事实。",
            build_triage_prompt(event, context_text),
            temperature=0.1,
        )
        parsed = parse_triage(value)
        if parsed is None:
            base["reason"] = "malformed_triage_output"
            return base, llm_rules
        parsed["state"] = "done"
        parsed.setdefault("llm_usage", getattr(provider, "last_usage", None))
        return parsed, llm_rules
    except Exception as error:  # fail-open: external API jitter must not drop alerts
        logger.warning("watch_triage_fallback event_id=%s error=%s", event["_id"], type(error).__name__)
        base["reason"] = f"triage_error:{type(error).__name__}"[:120]
        return base, llm_rules


def _rule_allows_auto_catchup(rule: dict, triage_or_relevant) -> bool:
    if not rule.get("enabled", True):
        return False
    policy = rule.get("auto_catchup", "off")
    if policy == "always":
        return True
    if policy != "relevant_only":
        return False
    if isinstance(triage_or_relevant, dict):
        return (
            bool(rule.get("llm_triage", True))
            and triage_or_relevant.get("state") == "done"
            and triage_or_relevant.get("is_relevant") is True
        )
    return bool(rule.get("llm_triage", True)) and triage_or_relevant is True


def should_auto_catchup(rules, triage_or_relevant) -> bool:
    return any(_rule_allows_auto_catchup(rule, triage_or_relevant) for rule in rules)


def refund_noise_deliveries(database, event, triage, rules, now, *, session=None):
    """Cancel queued deliveries judged noise when the responsible rule enables filtering."""
    item = database.watch_deliveries.find_one({"_id": event["_id"], "state": "queued"}, session=session)
    if item is None:
        return False
    resp_rule = database.watch_rules.find_one({"_id": item["rule_id"]}, session=session)
    if resp_rule is None:
        resp_rule = next((r for r in rules if r.get("_id") == item["rule_id"]), None)
    filterable = resp_rule.get("filter_noise", True) if resp_rule is not None else any(
        r.get("filter_noise", True) for r in rules
    )
    if not filterable:
        return False
    if session is not None:
        return delivery._cancel_in_tx(database, item, "filtered_noise", session)
    return delivery.finish(database, item, "queued", "skipped", "filtered_noise")


def _persist_enrichment(database, event, segments, context_text, triage, rules, moment):
    paragraphs = [
        {"start_time": p["start"], "end_time": p["end"], "text": p["text"]}
        for p in context_paragraphs(segments)
    ]
    prev_enrich = event.get("enrichment") or {}
    prev_ready = prev_enrich.get("ready_at")
    deadline_at = prev_enrich.get("deadline_at") or enrichment_deadline(
        event["first_at"], prev_ready if isinstance(prev_ready, datetime) else None
    )
    relevant = triage.get("is_relevant", True)

    def commit(session):
        res = database.watch_events.update_one(
            {"_id": event["_id"], "enrichment.state": "processing"},
            {"$set": {
                "context_text": context_text or str(event.get("text") or ""),
                "context_paragraphs": paragraphs,
                "triage": {key: value for key, value in triage.items() if value is not None},
                "enrichment": {
                    "state": "done",
                    "ready_at": prev_enrich.get("ready_at"),
                    "deadline_at": deadline_at,
                    "done_at": moment,
                },
            }},
            session=session,
        )
        if not res.matched_count:
            return False
        if relevant is False:
            refund_noise_deliveries(database, event, triage, rules, moment, session=session)
        return True

    return bool(delivery._run_tx(database, commit))


def run_once(database, now: datetime | None = None):
    """Claim due events, build context, triage, optionally escalate; returns processed count."""
    if not watch_enabled():
        return 0
    moment = _as_utc(now) if now is not None else datetime.now(UTC)
    # Recover stale processing leases first so restarts resume without extending deadline_at.
    database.watch_events.update_many(
        {"enrichment.state": "processing", "enrichment.lease_until": {"$lte": moment}},
        {"$set": {"enrichment.state": "pending"}},
    )
    processed = 0
    due = list(database.watch_events.find({
        "enrichment.state": "pending", "enrichment.ready_at": {"$lte": moment},
    }, {"rule_ids": 1, "channel_id": 1, "epoch": 1, "first_at": 1, "recording_id": 1,
        "source": 1, "pre_seconds": 1, "post_seconds": 1, "epg_program": 1, "term": 1, "text": 1,
        "enrichment": 1})
    .sort("enrichment.ready_at", 1).limit(20))
    for event in due:
        claimed = database.watch_events.update_one(
            {"_id": event["_id"], "enrichment.state": "pending"},
            {"$set": {"enrichment.state": "processing", "enrichment.lease_until": moment + LEASE}},
        )
        if not claimed.matched_count:
            continue
        started = datetime.now(UTC)
        try:
            segments, _lower, _upper = collect_context(database, event, now=moment)
            context_text = join_context(segments)
            rules = _triage_rules(database, event)
            triage, _llm_rules = triage_event(database, event, context_text, rules)
            triage["at"] = moment
            if not _persist_enrichment(database, event, segments, context_text, triage, rules, moment):
                continue
            escalated = False
            if should_auto_catchup(rules, triage):
                result = escalate_event(database, event, now=moment)
                escalated = bool(result.get("recording_id"))
            elapsed_ms = int((datetime.now(UTC) - started).total_seconds() * 1000)
            logger.info("watch_enrich_done event_id=%s relevant=%s elapsed_ms=%s escalated=%s",
                        event["_id"], triage.get("is_relevant"), elapsed_ms, escalated)
            processed += 1
        except Exception:
            logger.exception("watch enrichment failed event_id=%s", event["_id"])
            database.watch_events.update_one(
                {"_id": event["_id"], "enrichment.state": "processing"},
                {"$set": {"enrichment.state": "pending",
                          "enrichment.ready_at": moment + timedelta(seconds=30)}},
            )
    return processed
