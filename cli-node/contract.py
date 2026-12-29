"""Run explicitly with pytest after packing. No database or application lifespan."""

import json
import os
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest
import uvicorn

from iptv_pilot.web import cli_api, main
from iptv_pilot.web.cli_contracts import StrictBody
from tests.test_cli_api import pair, request

pytest_plugins = ["tests.test_cli_api"]


@pytest.fixture
def endpoint():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        config = uvicorn.Config(main.app, lifespan="off", access_log=False, log_level="error")
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(200):
                if server.started:
                    break
                time.sleep(0.05)
            assert server.started
            yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            assert not thread.is_alive()


class Region(StrictBody):
    name: str


class Guide(StrictBody):
    region: Region | None


def test_live_contract(service, endpoint, monkeypatch):
    http, db = service
    info = pair(http, "read", "content", "subscribe")
    db.channels.find.return_value.sort.return_value.skip.return_value.limit.return_value = [
        {"channel_id": "demo", "name": "Demo"}
    ]
    entry = os.getenv("PILOT_NODE_ENTRY", Path(__file__).parent / "dist/main.js")
    env = {**os.environ, "IPTV_PILOT_URL": endpoint, "IPTV_PILOT_TOKEN": info["token"]}
    env.pop("WEB_API_TOKEN")

    def run(*args, code=0, stdin=""):
        proc = subprocess.run(
            ["node", entry, *args],
            env=env,
            input=stdin,
            capture_output=True,
            encoding="utf8",
            timeout=30,
        )
        assert info["token"] not in proc.stdout + proc.stderr
        assert proc.returncode == code and not proc.stderr
        return json.loads(proc.stdout)

    def cli(*args):
        return run(*args, "--json")["data"]

    assert cli("capabilities") == request(http, "/capabilities", info["token"])
    assert cli("capabilities", "list") == request(http, "/manifest", info["token"])
    assert cli("channels", "list") == {
        "items": [{"channel_id": "demo", "name": "Demo"}],
        "next_offset": None,
    }
    assert cli("call", "recordings.list", "--input", '{"status":null}') == cli("recordings", "list")
    plan = cli("call", "subscriptions.preview", "--input", '{"keyword":"Demo"}')
    assert not plan["parameters"]["push_enabled"]
    params = json.dumps({"plan_id": plan["plan_id"]})
    assert (
        run("call", "subscriptions.apply", "--input", params, "--json", code=6)["error"]["code"]
        == "approval_required"
    )
    request(http, "/plans/" + plan["plan_id"] + "/approve", body={})
    assert cli("call", "subscriptions.apply", "--input", params) == cli(
        "subscriptions", "apply", "--plan", plan["plan_id"]
    )

    # Exercise fresh Pydantic definitions without rebuilding the client or its fixture.
    key = "guide.today"
    monkeypatch.setitem(
        cli_api.REGISTRY,
        key,
        cli_api.Capability(
            "Synthetic guide",
            "read",
            "read",
            Guide,
            Guide,
            lambda body, _: cli_api.ok(**body.model_dump()),
        ),
    )
    schema = cli("capabilities", "describe", key)["inputSchema"]
    assert {"$ref": "#/$defs/Region"} in schema["properties"]["region"]["anyOf"]
    for value in [{"region": {"name": "Demo"}}, {"region": None}]:
        assert cli("call", key, "--input", json.dumps(value)) == value
    run("call", key, "--input", '{"region":{"name":2}}', "--json", code=2)
    tools = run("mcp", "stdio", stdin='{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n')["result"][
        "tools"
    ]
    assert key in {t["name"] for t in tools}
    assert all(not t["name"].startswith("subscriptions.") for t in tools)
    monkeypatch.delitem(cli_api.REGISTRY, key)
    run("call", key, "--input", '{"region":null}', "--json", code=4)
    request(http, "/tokens/" + info["id"], method="DELETE")
    run("capabilities", "list", "--json", code=3)
