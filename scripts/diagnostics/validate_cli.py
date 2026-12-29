"""Run python -m scripts.diagnostics.validate_cli with mongod and cached uv build dependencies."""

import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from pymongo import MongoClient

ROOT = Path(__file__).resolve().parents[2]
HOST = "127.0.0.1"
PREFIX = "/api/cli/v1"
TITLE = "海湾观察 Bay Watchlist"


def port():
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        return sock.getsockname()[1]


@contextmanager
def running(args, cwd, env):
    process = subprocess.Popen(
        args, cwd=cwd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    try:
        yield process
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def install(tmp):
    # Build from a copy so packaging metadata never lands in the checkout.
    shutil.copytree(
        ROOT / "cli",
        tmp / "src",
        ignore=shutil.ignore_patterns("build", "dist", "*.egg-info", "__pycache__", ".venv"),
    )
    venv = tmp / "client"
    binary = venv / ("Scripts" if os.name == "nt" else "bin")
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", venv], check=True)
    subprocess.run(
        ["uv", "--offline", "pip", "install", "--python", venv, "./src"], cwd=tmp, check=True
    )
    return binary / ("iptv-pilot.exe" if os.name == "nt" else "iptv-pilot")


def seed(db):
    now = datetime.now(UTC)
    db.epg_programs.insert_many(
        [
            dict(
                title=TITLE,
                channel_id="demo",
                start_time=now + timedelta(hours=i),
                end_time=now + timedelta(hours=i + 1),
            )
            for i in (1, 2)
        ]
    )
    rid = db.recordings.insert_one(
        dict(
            channel_id="demo",
            program_title=TITLE,
            start_time=now,
            status="summarized",
            file_path="/private/canary",
        )
    ).inserted_id
    sid = db.summaries.insert_one(
        dict(
            recording_id=rid,
            program_title=TITLE,
            created_at=now,
            summary_text="Synthetic summary",
            key_points=["password=canary"],
        )
    ).inserted_id
    db.transcripts.insert_one(
        dict(recording_id=rid, segments=[dict(start=0, end=1, text="Synthetic excerpt")])
    )
    return str(rid), str(sid)


def exercise(http, db, binary, tmp, env, admin):
    rid, sid = seed(db)

    def api(method, path, token=admin, body=None, denied=False):
        response = http.request(
            method, PREFIX + path, json=body, headers={"Authorization": "Bearer " + token}
        )
        assert admin not in response.text
        if denied:
            assert response.status_code in (401, 403) and not response.json()["ok"]
            return
        response.raise_for_status()
        return response.json()["data"]

    pair = api("POST", "/tokens", body=dict(name="demo", scopes=["read", "content", "subscribe"]))
    token = pair["token"]
    assert token != admin
    assert http.get("/api/channels", headers={"Authorization": "Bearer " + token}).status_code in (
        401,
        403,
    )

    def cli(*args, lang="en", error=None):
        run = subprocess.run(
            [binary, *args, "--lang", lang, "--json"],
            cwd=tmp,
            env=dict(env, IPTV_PILOT_URL=str(http.base_url).rstrip("/"), IPTV_PILOT_TOKEN=token),
            capture_output=True,
            encoding="utf-8",
            timeout=20,
        )
        assert all(secret not in run.stdout + run.stderr for secret in (admin, token, "canary"))
        result = json.loads(run.stdout)
        if error:
            assert run.returncode and not result["ok"] and result["error"]["code"] == error
            return
        assert run.returncode == 0 and result["ok"], result.get("error", {}).get("code")
        return result["data"]

    assert cli("doctor")["version"]
    assert "epg search" in cli("capabilities")["commands"]
    for lang, keyword in (("zh", "海湾观察"), ("en", "Bay Watchlist")):
        page = cli("epg", "search", keyword, "--limit", "1", lang=lang)
        assert page["items"][0]["title"] == TITLE and page["next_offset"] == 1
        assert cli("epg", "search", keyword, "--offset", "1", lang=lang)["next_offset"] is None
        assert not cli("epg", "search", "absent", lang=lang)["items"]
        assert cli("recordings", "list", "--limit", "1", lang=lang)["items"][0]["id"] == rid
        summary = cli("summaries", "show", sid, lang=lang)
        assert (
            summary["summary_text"] == "Synthetic summary" and "[redacted]" in summary["key_points"]
        )
        assert cli("transcripts", "show", rid, lang=lang)["items"][0]["text"] == "Synthetic excerpt"

    preview = cli("subscriptions", "preview", "--keyword", "海湾观察", "--no-push", lang="zh")
    pid = preview["plan_id"]
    path = "/plans/" + pid
    apply = ("subscriptions", "apply", "--plan", pid)
    api("GET", path, token, denied=True)
    api("POST", path + "/approve", token, {}, denied=True)
    cli(*apply, error="approval_required")
    assert not db.subscriptions.count_documents({})
    plan = api("GET", path)
    assert plan["token_id"] == pair["id"] and not plan["approved"]
    assert all(
        plan[k] == preview[k]
        for k in ("parameters", "effects", "matches", "truncated", "expires_at")
    )
    assert plan["parameters"]["keyword"] == "海湾观察" and plan["effects"]["push_enabled"] is False
    assert len(plan["matches"]) == 2 and not plan["truncated"]
    assert api("POST", path + "/approve", body={})["approved"]
    sub = cli(*apply)["subscription_id"]
    assert (
        cli(*apply, lang="zh")["subscription_id"] == sub
        and db.subscriptions.count_documents({}) == 1
    )
    assert api("DELETE", "/tokens/" + pair["id"])["revoked"]
    cli("capabilities", error="invalid_token")


def main():
    if not __debug__:
        raise SystemExit("Run without -O to enable checks")
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        binary = install(tmp)
        env = {
            k: os.environ[k]
            for k in ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT")
            if k in os.environ
        }
        env.update(
            HOME=directory, USERPROFILE=directory, TEMP=directory, TMP=directory, PYTHONUTF8="1"
        )
        mongo = port()
        uri = f"mongodb://{HOST}:{mongo}/?directConnection=true"
        data = tmp / "db"
        data.mkdir()
        with (
            running(
                ["mongod", "--dbpath", data, "--bind_ip", HOST, "--port", str(mongo)], tmp, env
            ),
            MongoClient(uri, serverSelectionTimeoutMS=20000) as client,
        ):
            client.admin.command("ping")
            admin = secrets.token_hex(32)
            for enabled, key in (("0", admin), ("1", ""), ("1", admin)):
                web = port()
                server = dict(
                    env,
                    MONGODB_URI=uri,
                    MONGODB_DATABASE="cli_test",
                    CLI_API_ENABLED=enabled,
                    WEB_API_TOKEN=key,
                    RECORDINGS_ROOT=directory,
                    MEDIA_CACHE_DIR=str(tmp / "cache"),
                )
                with (
                    running(
                        [
                            sys.executable,
                            "-m",
                            "uvicorn",
                            "iptv_pilot.web.main:app",
                            "--app-dir",
                            ROOT,
                            "--host",
                            HOST,
                            "--port",
                            str(web),
                        ],
                        tmp,
                        server,
                    ) as process,
                    httpx.Client(base_url=f"http://{HOST}:{web}", trust_env=False) as http,
                ):
                    for _ in range(300):
                        if process.poll() is not None:
                            raise RuntimeError("Temporary server exited")
                        try:
                            response = http.get(PREFIX + "/capabilities")
                            break
                        except httpx.ConnectError:
                            time.sleep(0.1)
                    else:
                        raise TimeoutError("Temporary server unavailable")
                    if enabled == "0" or not key:
                        assert response.status_code == 404
                    else:
                        exercise(http, client.cli_test, binary, tmp, env, admin)
    print("CLI acceptance passed")


if __name__ == "__main__":
    main()
