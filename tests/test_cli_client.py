import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from cli import iptv_pilot_cli as cli

TOKEN = "synthetic-restricted"
CAPS = dict(
    version="v1",
    timezone="UTC",
    scopes=["read", "content", "subscribe"],
    commands=list(cli.COMMANDS),
)


@pytest.fixture
def api(monkeypatch, tmp_path):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            assert self.headers["Authorization"] == "Bearer " + TOKEN
            assert self.headers["X-Request-ID"]
            assert self.path.startswith("/api/cli/v1/")
            url = urlsplit(self.path)
            path = url.path.removeprefix("/api/cli/v1")
            body = json.loads(
                self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"null"
            )
            server.calls.append((self.command, path, parse_qs(url.query), body))
            data = {
                "/capabilities": server.caps,
                "/recordings": {"items": server.recordings, "next_offset": None},
                "/subscriptions/preview": {"plan_id": "demo", "push_enabled": False},
                "/subscriptions/apply": {"subscription_id": "s1"},
                "/summaries/x": {"summary": "example"},
            }.get(path, {"items": [], "next_offset": None})
            status, obj = server.override or (200, dict(ok=True, data=data))
            self.send_response(status)
            self.send_header("X-Request-ID", "trace1")
            if status == 302:
                self.send_header("Location", server.url + "/unexpected")
            self.end_headers()
            try:
                self.wfile.write(obj if isinstance(obj, bytes) else json.dumps(obj).encode())
            except OSError:
                pass

        do_POST = do_GET

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.url = f"http://127.0.0.1:{server.server_port}"
        server.override = server.delay = None
        server.calls = []
        server.recordings = []
        # Simulate losing a response after the server has processed the request.
        original = cli.http.client.HTTPConnection.getresponse

        def receive(connection):
            response = original(connection)
            if server.delay == server.calls[-1][1]:
                server.delay = None
                response.close()
                raise TimeoutError
            return response

        monkeypatch.setattr(cli.http.client.HTTPConnection, "getresponse", receive)
        server.caps = CAPS.copy()
        monkeypatch.setenv("IPTV_PILOT_URL", server.url)
        monkeypatch.setenv("IPTV_PILOT_TOKEN", TOKEN)
        monkeypatch.setattr(cli, "PROFILE", tmp_path / "client" / "profile")
        thread = threading.Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


@pytest.fixture
def run(capsys):
    def invoke(args, status=0):
        assert cli.main(args.split()) == status
        out, err = capsys.readouterr()
        assert TOKEN not in err + out
        obj = json.loads(out)
        assert obj["request_id"] and obj["ok"] == (status == 0)
        return obj

    return invoke


@pytest.mark.parametrize(
    "args,path,query",
    [
        (
            "epg search 海湾观察 --offset 2",
            "/epg/search",
            dict(q=["海湾观察"], limit=["20"], offset=["2"]),
        ),
        (
            "recordings list --limit 3 --status done",
            "/recordings",
            dict(limit=["3"], offset=["0"], status=["done"]),
        ),
        (
            "transcripts show x --offset 4",
            "/recordings/x/transcript",
            dict(limit=["20"], offset=["4"]),
        ),
        ("summaries show x", "/summaries/x", {}),
        ("capabilities", "/capabilities", {}),
        ("doctor", "/capabilities", {}),
    ],
)
def test_reads(api, run, args, path, query):
    assert run("--json " + args)["request_id"] == "trace1"
    assert api.calls[-1] == ("GET", path, query, None)


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_summarized_partial_recording(api, run, lang):
    row = {"status": "summarized", "partial": True}
    api.recordings = [row]
    assert run(f"--json --lang {lang} recordings list")["data"]["items"] == [row]


def test_plan(api, run):
    run("subscriptions preview --keyword 海湾观察 --no-push --json")
    assert api.calls[-1] == (
        "POST",
        "/subscriptions/preview",
        {},
        dict(keyword="海湾观察", push_enabled=False),
    )
    api.delay = "/subscriptions/apply"
    cmd = "subscriptions apply --plan demo --timeout 10 --json"
    assert run(cmd, 5)["error"]["retryable"]
    assert len(api.calls) == 4
    for _ in range(2):
        assert run(cmd)["data"] == {"subscription_id": "s1"}
        assert api.calls[-1] == ("POST", "/subscriptions/apply", {}, {"plan_id": "demo"})


def test_timeout(api, run):
    api.delay = "/recordings"
    run("recordings list --timeout 10 --json")
    assert api.calls[-1] == api.calls[-2]
    api.delay = "/subscriptions/preview"
    assert not run("subscriptions preview --keyword demo --timeout 10 --json", 5)["error"][
        "retryable"
    ]
    assert len(api.calls) == 5


@pytest.mark.parametrize("status,exit_code", [(404, 4), (200, 4), (302, 4), (403, 3), (503, 6)])
def test_failure(api, run, status, exit_code):
    api.override = (
        status,
        (
            dict(ok=False, error=dict(code="denied", message=TOKEN, retryable=False))
            if status == 403
            else TOKEN.encode()
        ),
    )
    response = run("doctor --json", exit_code)
    assert response["error"]["retryable"] == (status == 503)
    assert len(api.calls) == 1


def test_scopes(api, run):
    api.caps["scopes"] = ["read"]
    run("summaries show x --json", 3)
    api.caps["commands"] = []
    run("epg search x --json", 4)
    api.caps["scopes"] = ["admin"]
    run("--json doctor", 3)
    assert len(api.calls) == 3


@pytest.mark.parametrize(
    "args",
    [
        "summaries show ..",
        "transcripts show a/b",
        "recordings list --limit 0",
        "doctor --token " + TOKEN,
        "--timeout nan doctor",
        "tokens issue",
    ],
)
def test_invalid(api, run, args):
    run(args + " --json", 2)
    assert not api.calls


def test_pair(api, run, monkeypatch):
    monkeypatch.delenv("IPTV_PILOT_URL")
    monkeypatch.delenv("IPTV_PILOT_TOKEN")
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda: api.url)
    monkeypatch.setattr(cli.getpass, "getpass", lambda _: TOKEN)
    run("profile pair --json")
    if os.name == "nt":
        assert TOKEN.encode() not in cli.PROFILE.read_bytes()
    else:
        assert cli.PROFILE.stat().st_mode & 0o077 == 0
    run("doctor --json")
    monkeypatch.setenv("IPTV_PILOT_URL", api.url)
    run("doctor --json", 2)
    assert len(api.calls) == 2


def test_redaction(api, run):
    api.caps.update(token="hidden", detail=TOKEN)
    data = run("doctor --json")["data"]
    assert "token" not in data and data["detail"] == "[redacted]"


@pytest.mark.parametrize("lang,label", [("zh", "关键词"), ("en", "Search term")])
def test_help(lang, label, capsys):
    with pytest.raises(SystemExit) as result:
        cli.main(["epg", "search", "--help", "--lang", lang])
    assert result.value.code == 0
    assert label in capsys.readouterr().out


@pytest.mark.parametrize(
    "url",
    [
        "http://example.invalid",
        "https://user@example.invalid",
        "https://example.invalid/path",
        "https://example.invalid?token=x",
    ],
)
def test_invalid_origin(api, run, monkeypatch, url):
    monkeypatch.setenv("IPTV_PILOT_URL", url)
    run("doctor --json", 2)
    assert not api.calls


@pytest.mark.parametrize(
    "group,lang,label",
    [
        ("summaries", "zh", "摘要 ID"),
        ("summaries", "en", "Summary ID"),
        ("transcripts", "zh", "录像 ID"),
        ("transcripts", "en", "Recording ID"),
    ],
)
def test_show_help(group, lang, label, capsys):
    with pytest.raises(SystemExit) as result:
        cli.main([group, "show", "--help", "--lang", lang])
    assert result.value.code == 0
    assert label in capsys.readouterr().out
