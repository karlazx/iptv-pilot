"""Persist one email intent per watch event before attempting SMTP."""

import smtplib
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from pymongo import ReturnDocument

from iptv_pilot.push.providers import EmailProvider
from iptv_pilot.push.settings import load_config
from iptv_pilot.watch import enabled
from iptv_pilot.watch.rules import within_quiet_hours

MAX_AGE = timedelta(minutes=5)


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
    for event_id in sorted(ids):
        event = database.watch_events.find_one({"_id": event_id}, session=session)
        if event["notification_state"] != "pending":
            continue
        reasons = []
        for rule in database.watch_rules.find({"_id": {"$in": event["rule_ids"]}}, session=session).sort("_id", 1):
            reason = skip_reason(rule, now)
            if reason:
                reasons.append(reason)
                continue
            local_day = now.astimezone(ZoneInfo(rule["time_rule"]["timezone"])).date().isoformat()
            day_id = f"{rule['_id']}:{local_day}"
            count = database.watch_delivery_days.find_one({"_id": day_id}, session=session)
            if (count or {}).get("count", 0) >= rule["daily_limit"]:
                reasons.append("daily_limit")
                continue
            database.watch_delivery_days.update_one({"_id": day_id}, {"$inc": {"count": 1},
                "$setOnInsert": {"expires_at": now + timedelta(days=3)}}, upsert=True, session=session)
            database.watch_deliveries.insert_one({
                "_id": event_id, "rule_id": rule["_id"], "day_id": day_id, "state": "queued",
                "expires_at": min(event["first_at"], now) + MAX_AGE,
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
            return
        if state in {"skipped", "failed"}:
            database.watch_delivery_days.update_one({"_id": item["day_id"], "count": {"$gt": 0}},
                {"$inc": {"count": -1}}, session=session)
        set_status(database, item["_id"], state, reason, session)

    with database.client.start_session() as session:
        session.with_transaction(update)


def send_once(database, now, provider=EmailProvider):
    for old in database.watch_deliveries.find({"state": "sending", "lease_until": {"$lte": now}}).limit(20):
        finish(database, old, "sending", "unknown", "delivery_interrupted")
    for old in database.watch_deliveries.find({"state": "queued", "expires_at": {"$lte": now}}).limit(20):
        finish(database, old, "queued", "skipped", "expired")
    item = database.watch_deliveries.find_one_and_update({"state": "queued", "expires_at": {"$gt": now}},
        {"$set": {"state": "sending", "lease_until": now + timedelta(minutes=10)}},
        sort=[("expires_at", 1)], return_document=ReturnDocument.AFTER)
    if not item:
        return
    rule = database.watch_rules.find_one({"_id": item["rule_id"]})
    event = database.watch_events.find_one({"_id": item["_id"]})
    email = load_config(database)["email"]
    check_at = datetime.now(UTC)
    reason = skip_reason(rule, check_at)
    if not reason and (not enabled() or not event):
        reason = "disabled"
    if not reason and (check_at >= item["expires_at"] or item["local_day"] !=
                       check_at.astimezone(ZoneInfo(rule["time_rule"]["timezone"])).date().isoformat()
                       or item["timezone"] != rule["time_rule"]["timezone"]):
        reason = "expired"
    if not reason and not (email.get("host") and (email.get("sender") or email.get("username")) and email.get("recipient")):
        reason = "email_unconfigured"
    if reason:
        finish(database, item, "sending", "skipped", reason)
        return
    try:
        delivered = provider(email).push_text(
            f"直播内容关注 · 待确认\n{event['term']} · {event['channel_id']}\n"
            f"{event['first_at'].isoformat()}\n{event['text']}"
        )
    except (smtplib.SMTPAuthenticationError, smtplib.SMTPRecipientsRefused,
            smtplib.SMTPSenderRefused, smtplib.SMTPDataError):
        finish(database, item, "sending", "failed", "email_rejected")
    except Exception:
        finish(database, item, "sending", "unknown", "delivery_interrupted")
    else:
        state, reason = ("sent", None) if delivered else ("failed", "email_rejected")
        finish(database, item, "sending", state, reason)
