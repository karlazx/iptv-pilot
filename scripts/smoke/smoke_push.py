#!/usr/bin/env python3
"""Send the latest summary through SMTP without printing credentials or message content."""

from __future__ import annotations

from iptv_pilot.common.db import connect_database
from iptv_pilot.push.providers import EmailProvider


def main() -> None:
    database = connect_database()
    summary = database.summaries.find_one(sort=[("created_at", -1)])
    if not summary:
        raise SystemExit("no summary available for push smoke test")
    recording = database.recordings.find_one({"_id": summary.get("recording_id")}) or {}
    summary.setdefault("start_time", recording.get("start_time"))
    EmailProvider().push_summary(summary)
    print("EMAIL_OK smtp_server_accepted=true")


if __name__ == "__main__":
    main()
