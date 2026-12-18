"""Persist one email intent per watch event, then deliver the rich flash brief.

Reserve keeps the silent-hours / daily-budget semantics from Watch 1.0 and adds
``ready_at``: the delivery waits until the enrichment worker converged the
context and triage (45–90s after the hit, hard-capped), so the alert that leaves
the box is an HTML intel brief with the bound EPG program, brief points, an
optional inline screenshot (CID) and action deep links — instead of the old
four-line text stub.
"""

import html
import logging
import smtplib
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from iptv_pilot.push.providers import EmailProvider
from iptv_pilot.push.settings import load_config
from iptv_pilot.watch import enabled
from iptv_pilot.watch.rules import within_quiet_hours
from iptv_pilot.watch.settings import media_path, media_root

logger = logging.getLogger(__name__)

MAX_AGE = timedelta(minutes=5)
MAX_INLINE_BYTES = 512 * 1024
CONTEXT_EXCERPT = 600
ENRICHMENT_DEADLINE = timedelta(seconds=90)


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _run_tx(database, fn):
    client = getattr(database, "client", None)
    if client is not None and hasattr(client, "start_session"):
        with client.start_session() as session:
            return session.with_transaction(fn)
    return fn(None)


def setup(database):
    database.watch_deliveries.create_index([("state", 1), ("expires_at", 1)])
    database.watch_delivery_days.create_index("expires_at", expireAfterSeconds=0)


def skip_reason(rule, now):
    if not rule or not rule["enabled"] or not rule["notify"]:
        return "disabled"
    if within_quiet_hours(rule, now):
        return "quiet_hours"
    return None


def reserve(database, ids, now, session):
    moment = _as_utc(now)
    for event_id in sorted(ids):
        event = database.watch_events.find_one({"_id": event_id}, session=session)
        if not event or event.get("notification_state") != "pending":
            continue
        reasons = []
        enrichment = event.get("enrichment")
        has_enrichment = isinstance(enrichment, dict)
        triage = event.get("triage") or {}
        for rule in database.watch_rules.find({"_id": {"$in": event["rule_ids"]}}, session=session).sort("_id", 1):
            reason = skip_reason(rule, moment)
            if reason:
                reasons.append(reason)
                continue
            local_day = moment.astimezone(ZoneInfo(rule["time_rule"]["timezone"])).date().isoformat()
            day_id = f"{rule['_id']}:{local_day}"
            count = database.watch_delivery_days.find_one({"_id": day_id}, session=session)
            if (count or {}).get("count", 0) >= rule["daily_limit"]:
                reasons.append("daily_limit")
                continue
            if (has_enrichment and enrichment.get("state") == "done"
                    and triage.get("is_relevant") is False and rule.get("filter_noise", True)):
                set_status(database, event_id, "skipped", "filtered_noise", session)
                break
            ready_at = enrichment.get("ready_at") or moment if has_enrichment else moment
            deadline_at = (
                enrichment.get("deadline_at") or (_as_utc(event["first_at"]) + ENRICHMENT_DEADLINE)
                if has_enrichment else None
            )
            database.watch_delivery_days.update_one({"_id": day_id}, {"$inc": {"count": 1},
                "$setOnInsert": {"expires_at": moment + timedelta(days=3)}}, upsert=True, session=session)
            database.watch_deliveries.insert_one({
                "_id": event_id, "rule_id": rule["_id"], "day_id": day_id, "state": "queued",
                "expires_at": min(_as_utc(event["first_at"]), moment) + MAX_AGE, "ready_at": ready_at,
                "deadline_at": deadline_at,
                "local_day": local_day, "timezone": rule["time_rule"]["timezone"],
            }, session=session)
            set_status(database, event_id, "queued", None, session)
            break
        else:
            reason = next((value for value in ("daily_limit", "quiet_hours") if value in reasons), "disabled")
            set_status(database, event_id, "skipped", reason, session)


def set_status(database, event_id, state, reason, session):
    database.watch_events.update_one({"_id": event_id}, {"$set": {
        "notification_state": state, "notification_reason": reason,
    }}, session=session)


def finish(database, item, previous, state, reason=None):
    def update(session):
        changed = database.watch_deliveries.update_one({"_id": item["_id"], "state": previous},
            {"$set": {"state": state, "reason": reason}}, session=session)
        if not changed.matched_count:
            return False
        if state in {"skipped", "failed"}:
            database.watch_delivery_days.update_one({"_id": item["day_id"], "count": {"$gt": 0}},
                {"$inc": {"count": -1}}, session=session)
        set_status(database, item["_id"], state, reason, session)
        return True

    return bool(_run_tx(database, update))


def _extension_route(route):
    try:
        from iptv_pilot.extensions import load_host

        return any(page.get("route") == route for page in load_host().pages)
    except Exception:
        return False


def _inline_screenshot(event, now=None):
    """Return (cid, bytes, subtype) for the first fresh screenshot within budget."""
    moment = _as_utc(now) if now is not None else datetime.now(UTC)
    evidence = event.get("evidence") or {}
    if evidence.get("state") != "available":
        return None
    shots = evidence.get("screenshots") or []
    expires_at = evidence.get("expires_at")
    if not shots or (isinstance(expires_at, datetime) and _as_utc(expires_at) <= moment):
        return None
    shot = shots[0]
    if int(shot.get("bytes") or 0) > MAX_INLINE_BYTES:
        return None
    try:
        path = media_path(media_root(), shot["relative_path"])
        if not path.is_file() or path.stat().st_size > MAX_INLINE_BYTES:
            return None
        return (shot.get("id") or "shot-0", path.read_bytes(), "jpeg")
    except Exception:
        return None


def _alert_links(event_id, term, base):
    links = {
        "evidence": f"{base}/#/watch?event={event_id}",
        "escalate": f"{base}/#/watch?event={event_id}&escalate=1",
    }
    if _extension_route("qa"):
        from urllib.parse import quote

        links["qa"] = f"{base}/#/qa?q={quote(term or '')}"
    return links


def format_alert(event, web_base_url="", *, include_shot=False, degraded=False) -> tuple[str, str, str]:
    """(subject, text/plain, text/html) — brief points / context fail-open excerpt."""
    event_id = str(event["_id"])
    term = str(event.get("term") or "")
    program = (event.get("epg_program") or {}).get("title") or ""
    triage = event.get("triage") or {}
    headline = str(triage.get("headline") or "").strip()
    points = [str(point) for point in (triage.get("brief_points") or []) if str(point).strip()][:3]
    context = str(event.get("context_text") or event.get("text") or "").strip()
    started = event.get("first_at")
    if isinstance(started, datetime):
        started = started.astimezone().strftime("%Y-%m-%d %H:%M")
    subject = f"直播关注快讯 · {term}" + (f" · {program}" if program else "")
    if degraded:
        subject += " · 语境未齐"

    lines = [
        "📡 IPTVPilot 实时关注快讯",
        f"命中词：{term}",
        f"频道：{event.get('channel_id') or '未知'}",
        f"时间：{started or '未知'}",
    ]
    if program:
        lines.append(f"所属节目：{program}")
    if degraded:
        lines += ["", "说明：周边完整语境与智能提炼超时未齐（降级发送），当前仅附命中片段。"]
    if headline:
        lines += ["", f"快讯：{headline}"]
    if points:
        lines += ["", "要点："] + [f"- {point}" for point in points]
    excerpt = context if len(context) <= CONTEXT_EXCERPT else context[:CONTEXT_EXCERPT] + "…"
    lines += ["", "命中语境：", excerpt]
    if web_base_url:
        links = _alert_links(event_id, term, web_base_url.rstrip("/"))
        lines += ["", "行动链接：", f"▶ 查看现场证据与回放：{links['evidence']}",
                  f"⚡ 追录当期完整节目：{links['escalate']}"]
        if "qa" in links:
            lines.append(f"💬 知识库问答查证：{links['qa']}")
    text_body = "\n".join(lines)

    esc = html.escape
    points_html = "".join(
        f"<li style='margin:0 0 6px;line-height:1.7;'>{esc(point)}</li>" for point in points)
    degraded_html = (
        "<div style='margin:0 0 12px;padding:10px 12px;border-radius:10px;"
        "background:#fff7ed;border:1px solid #fed7aa;color:#9a3412;font-size:13px;'>"
        "说明：周边完整语境与智能提炼超时未齐（降级发送），当前仅附命中片段。</div>"
        if degraded else ""
    )
    headline_html = (
        f"<p style='margin:0 0 12px;font-size:15px;font-weight:750;line-height:1.7;'>{esc(headline)}</p>"
        if headline else "")
    points_block = (
        f"<h3 style='margin:0 0 8px;font-size:14px;'>核心快讯</h3><ol style='margin:0;padding-left:20px;"
        f"font-size:14px;color:#3d495c;'>{points_html}</ol>" if points else "")
    context_block = (
        "<h3 style='margin:16px 0 8px;font-size:14px;'>命中完整语境</h3>"
        f"<p style='margin:0;white-space:pre-wrap;font-size:13px;line-height:1.8;color:#3d495c;"
        f"background:#f8f9fc;border:1px solid #e4e8f0;border-radius:12px;padding:12px 14px;'>"
        f"{esc(excerpt)}</p>")
    screenshot_html = "<div style='margin:0 0 14px;'><img src='cid:shot-0' alt='现场截图' " \
        "style='max-width:100%;border-radius:12px;border:1px solid #e4e8f0;'></div>"
    buttons_html = ""
    if web_base_url:
        links = _alert_links(event_id, term, web_base_url.rstrip("/"))
        buttons = [
            (links["evidence"], "▶ 查看现场证据与回放", "#4c63d9", "#ffffff", "transparent"),
            (links["escalate"], "⚡ 追录当期完整节目", "#ffffff", "#152033", "#e4e8f0"),
        ]
        if "qa" in links:
            buttons.append((links["qa"], "💬 去知识库查证", "#ffffff", "#152033", "#e4e8f0"))
        buttons_html = "<div style='margin-top:18px;'>" + "".join(
            f"<a href='{esc(url)}' style='display:inline-block;padding:11px 16px;margin:0 8px 8px 0;"
            f"background:{bg};color:{fg};border:1px solid {border};border-radius:11px;"
            f"text-decoration:none;font-weight:700;font-size:13px;'>{esc(label)}</a>"
            for url, label, bg, fg, border in buttons) + "</div>"
    meta = f"{esc(str(event.get('channel_id') or ''))} · {esc(started or '未知')}"
    if program:
        meta += f" · 所属节目：{esc(program)}"
    html_body = (
        "<div style='margin:0;padding:20px;background:#f4f6fa;font-family:Inter,-apple-system,"
        "\"Segoe UI\",\"PingFang SC\",\"Microsoft YaHei\",sans-serif;'>"
        "<div style='max-width:640px;margin:0 auto;background:#fff;border:1px solid #e4e8f0;"
        "border-radius:16px;padding:24px;'>"
        "<div style='color:#4c63d9;font-weight:800;font-size:12px;letter-spacing:.12em;'>📡 实时关注快讯</div>"
        f"<h2 style='margin:10px 0 6px;font-size:19px;color:#152033;'>{esc(term)}</h2>"
        f"<div style='color:#6c778a;font-size:13px;margin-bottom:14px;'>{meta}</div>"
        f"{degraded_html}{screenshot_html if include_shot else ''}{headline_html}{points_block}{context_block}"
        f"{buttons_html}</div></div>")
    return subject, text_body, html_body


def _alert_html_with_shot(event, web_base_url, *, degraded=False, now=None):
    shot = _inline_screenshot(event, now=now)
    subject, text_body, html_body = format_alert(
        event, web_base_url, include_shot=shot is not None, degraded=degraded
    )
    if shot is None:
        return subject, text_body, html_body, None
    # Point the generic cid reference at whichever shot id the first screenshot used.
    if shot[0] != "shot-0":
        html_body = html_body.replace("cid:shot-0", f"cid:{shot[0]}")
    return subject, text_body, html_body, [shot]


def _cancel_in_tx(database, item, reason, session):
    changed = database.watch_deliveries.update_one(
        {"_id": item["_id"], "state": "queued"},
        {"$set": {"state": "skipped", "reason": reason}},
        session=session,
    )
    if not changed.matched_count:
        return False
    database.watch_delivery_days.update_one(
        {"_id": item["day_id"], "count": {"$gt": 0}},
        {"$inc": {"count": -1}},
        session=session,
    )
    set_status(database, item["_id"], "skipped", reason, session)
    return True


def _delivery_deadline(event, item) -> datetime:
    enrich = event.get("enrichment") or {}
    raw = enrich.get("deadline_at") or item.get("deadline_at")
    if isinstance(raw, datetime):
        return _as_utc(raw)
    return _as_utc(event["first_at"]) + ENRICHMENT_DEADLINE


def send_once(database, now, provider=EmailProvider):
    moment = _as_utc(now)
    for old in list(database.watch_deliveries.find({"state": "sending", "lease_until": {"$lte": moment}}).limit(20)):
        finish(database, old, "sending", "unknown", "delivery_interrupted")
    for old in list(database.watch_deliveries.find({"state": "queued", "expires_at": {"$lte": moment}}).limit(20)):
        finish(database, old, "queued", "skipped", "expired")

    candidates = list(
        database.watch_deliveries.find({"state": "queued", "expires_at": {"$gt": moment}})
        .sort([("expires_at", 1), ("_id", 1)])
        .limit(25)
    )
    claimed = None
    for candidate in candidates:
        def attempt(session, cid=candidate["_id"]):
            item = database.watch_deliveries.find_one({"_id": cid, "state": "queued"}, session=session)
            if not item:
                return ("skip", None)
            event = database.watch_events.find_one({"_id": item["_id"]}, session=session)
            rule = database.watch_rules.find_one({"_id": item["rule_id"]}, session=session)
            config = load_config(database)
            email = config["email"]
            reason = skip_reason(rule, moment)
            if not reason and (not enabled() or not event):
                reason = "disabled"
            if not reason and (
                moment >= _as_utc(item["expires_at"])
                or item["local_day"] != moment.astimezone(ZoneInfo(rule["time_rule"]["timezone"])).date().isoformat()
                or item["timezone"] != rule["time_rule"]["timezone"]
            ):
                reason = "expired"
            if reason:
                _cancel_in_tx(database, item, reason, session)
                return ("cancelled", reason)

            degraded = False
            enrich = event.get("enrichment")
            if isinstance(enrich, dict):
                e_state = enrich.get("state")
                if e_state == "done":
                    triage = event.get("triage") or {}
                    if triage.get("is_relevant") is False and (rule or {}).get("filter_noise", True):
                        if _cancel_in_tx(database, item, "filtered_noise", session):
                            logger.info("watch_delivery_skipped event_id=%s reason=filtered_noise", item["_id"])
                        return ("cancelled", "filtered_noise")
                else:
                    deadline = _delivery_deadline(event, item)
                    if moment < deadline:
                        return ("waiting", None)
                    degraded = True

            if not (email.get("host") and (email.get("sender") or email.get("username")) and email.get("recipient")):
                _cancel_in_tx(database, item, "email_unconfigured", session)
                return ("cancelled", "email_unconfigured")

            res = database.watch_deliveries.update_one(
                {"_id": item["_id"], "state": "queued"},
                {"$set": {"state": "sending", "lease_until": moment + timedelta(minutes=10), "degraded": degraded}},
                session=session,
            )
            if not res.matched_count:
                return ("skip", None)
            set_status(database, event["_id"], "sending", "enrichment_timeout" if degraded else None, session)
            return ("send", (item, event, config, degraded))

        outcome, payload = _run_tx(database, attempt)
        if outcome == "send":
            claimed = payload
            break

    if not claimed:
        return
    item, event, config, degraded = claimed
    email = config["email"]
    web_base_url = config.get("web_base_url", "")
    try:
        subject, text_body, html_body, shots = _alert_html_with_shot(
            event, web_base_url, degraded=degraded, now=moment
        )
        delivered = provider(email, web_base_url).send_rich(subject, text_body, html_body, inline_images=shots)
    except (smtplib.SMTPAuthenticationError, smtplib.SMTPRecipientsRefused,
            smtplib.SMTPSenderRefused, smtplib.SMTPDataError):
        finish(database, item, "sending", "failed", "email_rejected")
    except Exception:
        logger.exception("watch delivery failed event_id=%s", item["_id"])
        finish(database, item, "sending", "unknown", "delivery_interrupted")
    else:
        if delivered:
            state, reason = "sent", ("enrichment_timeout" if degraded else None)
        else:
            state, reason = "failed", "email_rejected"
        finish(database, item, "sending", state, reason)
        logger.info("watch_delivery_done event_id=%s state=%s degraded=%s reason=%s",
                    item["_id"], state, degraded, reason or "ok")
