import csv
from collections import Counter
from pathlib import Path

from fastapi.routing import APIRoute

from cli import iptv_pilot_cli as client
from iptv_pilot.settings import SECTIONS
from iptv_pilot.web import cli_api, main
from iptv_pilot.web.pagination import SPECS

CATALOG = Path(__file__).resolve().parents[1] / "docs/cli-coverage.csv"
# Web action -> reviewed CLI subset and minimum scope.
MAPPING = {
    "GET /api/epg/search": ("epg search", "read"),
    "GET /api/recordings": ("recordings list", "read"),
    "GET /api/summaries/{summary_id}": ("summaries show", "content"),
    "GET /api/recordings/{recording_id}/transcript": ("transcripts show", "content"),
    "POST /api/subscriptions/preview": ("subscriptions preview", "subscribe"),
    "POST /api/subscriptions": ("subscriptions apply", "subscribe+approval"),
}


def actions():
    for route in main.app.routes:
        if not isinstance(route, APIRoute):
            continue
        variants = {"/api/library/{kind}": SPECS, "/api/settings/managed/{section}": SECTIONS}
        for method in route.methods:
            for variant in variants.get(route.path, ["-"]):
                yield f"{method} {route.path}", variant, route.endpoint.__name__


def test_cli_coverage():
    with CATALOG.open(encoding="utf8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert Counter((r["route"], r["variant"], r["action"]) for r in rows) == Counter(actions())
    assert Counter(r["capability"] for r in rows if r["capability"] != "-") == Counter(
        cli_api.REGISTRY.keys()
    )
    for row in rows:
        route = row["route"]
        assert row["group"]
        capability = row["capability"]
        if capability != "-":
            assert cli_api.REGISTRY[capability].scope == row["minimum"].split("+")[0]
        if route == "GET /api/channels":
            assert capability == "channels.list"
            assert (row["status"], row["cli"], row["minimum"]) == ("node-only", "channels list", "read")
            assert row["basis"] == "subset" and row["test"] == "inventory+test_manifest_channels"
            continue
        command, minimum = MAPPING.get(route, ("-", "-"))
        assert (row["cli"], row["minimum"]) == (command, minimum)
        assert capability == command.replace(" ", ".")
        if command == "-":
            assert row["test"] == "inventory"
            assert (
                row["status"]
                == {
                    "no-command": "gap",
                    "privileged": "restricted",
                    "media": "transport",
                    "shell": "transport",
                }[row["basis"]]
            )
        else:
            assert row["status"] == "available" and row["basis"] == "subset"
            marker = "test_plan" if minimum.startswith("subscribe") else "test_reads"
            assert row["test"] == "inventory+" + marker
            assert command in client.COMMANDS
            assert command in cli_api.COMMANDS[minimum.split("+")[0]]
