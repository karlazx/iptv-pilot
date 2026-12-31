"""Synthetic API tests. No app lifespan, external services or persisted credentials."""

import os
import secrets
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import timedelta
from threading import Lock
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from bson import ObjectId
from fastapi.testclient import TestClient
from pymongo import MongoClient
from pymongo.errors import DuplicateKeyError, NetworkTimeout

from iptv_pilot.web import cli_api, main

ROOT = cli_api.PREFIX


class Store:
    """Small in-memory stand-in for the identity, plan and subscription collections."""

    def __init__(self):
        self.rows = {}
        self.lock = Lock()

    def create_index(self, *args, **kwargs):
        pass

    def insert_one(self, row):
        with self.lock:
            if row["_id"] in self.rows:
                raise DuplicateKeyError("duplicate")
            self.rows[row["_id"]] = deepcopy(row)

    def find(self, query):
        with self.lock:
            return [
                deepcopy(r)
                for r in self.rows.values()
                if all(self.matches(r.get(k), v) for k, v in query.items())
            ]

    @staticmethod
    def matches(value, target):
        if isinstance(target, dict):
            if "$gt" in target:
                return value > target["$gt"]
            return value != target["$ne"]
        return value == target

    def find_one(self, query, *args):
        return next(iter(self.find(query)), None)

    def update_one(self, query, op, upsert=False):
        if upsert:
            self.rows.setdefault(query["_id"], {**query, **op["$setOnInsert"]})
        row = self.find_one(query)
        if row:
            self.rows[row["_id"]].update(op.get("$set", {}))
        return SimpleNamespace(matched_count=int(bool(row)))

    def delete_one(self, query):
        return SimpleNamespace(deleted_count=int(bool(self.rows.pop(query["_id"], None))))


@pytest.fixture
def service(monkeypatch):
    db = SimpleNamespace(
        cli_tokens=Store(),
        cli_plans=Store(),
        cli_identity=Store(),
        subscriptions=Store(),
        channels=MagicMock(),
        epg_programs=MagicMock(),
        recordings=MagicMock(),
        summaries=MagicMock(),
        transcripts=MagicMock(),
    )
    monkeypatch.setattr(main, "database", db)
    monkeypatch.setenv("CLI_API_ENABLED", "1")
    monkeypatch.setenv("WEB_API_TOKEN", secrets.token_hex(32))
    return TestClient(main.app), db


def request(http, path, token=None, body=None, status=200, method=None):
    response = http.request(
        method or ("POST" if body is not None else "GET"),
        ROOT + path,
        headers={"Authorization": "Bearer " + (token or os.environ["WEB_API_TOKEN"])},
        json=body,
    )
    assert response.status_code == status, response.text
    obj = response.json()
    assert obj["ok"] == (status == 200)
    if not obj["ok"]:
        assert set(obj["error"]) == {"code", "message", "retryable"}
        return obj["error"]["code"]
    return obj["data"]


def pair(http, *scopes):
    return request(http, "/tokens", body={"name": "demo", "scopes": list(scopes)})


def test_gate_and_credentials(service, monkeypatch):
    http, db = service
    monkeypatch.delenv("CLI_API_ENABLED")
    request(http, "/tokens", body={}, status=404)
    monkeypatch.setenv("CLI_API_ENABLED", "1")
    with monkeypatch.context() as patch:
        patch.delenv("WEB_API_TOKEN")
        request(http, "/capabilities", "fake", status=404)
    assert http.get(ROOT + "/capabilities").status_code == 401
    request(http, "/capabilities", status=403)
    request(http, "/tokens", body={"name": "demo", "scopes": ["admin"]}, status=422)
    info = pair(http, "read")
    token = info["token"]
    assert token not in str(db.cli_tokens.rows)
    caps = request(http, "/capabilities", token)
    assert caps["commands"] == ["epg search", "recordings list"]
    content = pair(http, "content")["token"]
    assert request(http, "/capabilities", content)["commands"] == [
        "summaries show",
        "transcripts show",
    ]
    assert caps["version"] and caps["timezone"]
    assert (
        http.get("/api/subscriptions", headers={"Authorization": "Bearer " + token}).status_code
        == 401
    )
    request(http, "/tokens", token, {}, 403)
    request(http, "/tokens/" + info["id"], token, status=403, method="DELETE")
    request(http, "/subscriptions/preview", token, {"keyword": "demo"}, 403)
    request(http, "/summaries/" + str(ObjectId()), token, status=403)
    request(http, "/recordings/x/transcript", token, status=403)
    request(http, "/tokens/" + info["id"], method="DELETE")
    request(http, "/capabilities", token, status=401)


def preview(http, token):
    return request(
        http, "/subscriptions/preview", token, {"keyword": "海湾观察", "push_enabled": False}
    )


def test_review_and_binding(service, monkeypatch):
    http, db = service
    info = pair(http, "subscribe")
    token = info["token"]
    request(http, "/recordings", token, status=403)
    for body in [
        {"keyword": " "},
        {"keyword": "demo", "enabled": False},
        {"keyword": "demo", "push_enabled": "false"},
    ]:
        request(http, "/subscriptions/preview", token, body, 422)
    plan = preview(http, token)
    params = plan["parameters"]
    assert not params["push_enabled"] and not params["llm_enabled"]
    assert params["asr_enabled"] and params["live_asr_enabled"]
    assert plan["effects"]["continuous"] and plan["matches"] == []
    body = {"plan_id": plan["plan_id"]}
    path = "/plans/" + body["plan_id"]
    apply = "/subscriptions/apply"
    request(http, path, token, status=403)
    request(http, path + "/approve", token, {}, 403)
    review = request(http, path)
    assert all(review[k] == v for k, v in plan.items())
    assert token not in str(review)
    assert request(http, apply, token, body, 409) == "approval_required"
    request(http, path + "/approve", body={"extra": 1}, status=422)
    request(http, path + "/approve", body={})
    request(http, apply, pair(http, "subscribe")["token"], body, 404)
    request(http, apply, token, {**body, "keyword": "changed"}, 422)
    with monkeypatch.context() as patch:
        patch.setitem(db.cli_identity.rows["instance"], "nonce", "changed")
        request(http, apply, token, body, 409)
    with monkeypatch.context() as patch:
        patch.setitem(
            db.cli_plans.rows[ObjectId(body["plan_id"])]["preview"]["parameters"],
            "push_enabled",
            True,
        )
        request(http, apply, token, body, 409)
    with monkeypatch.context() as patch:
        later = cli_api.now() + timedelta(hours=1)
        patch.setattr(cli_api, "now", lambda: later)
        request(http, apply, token, body, 410)
        request(http, path + "/approve", body={}, status=410)
    request(http, "/tokens/" + info["id"], method="DELETE")
    request(http, apply, token, body, 401)
    request(http, path, status=409)
    assert not db.subscriptions.rows


def approved(http, token):
    pid = preview(http, token)["plan_id"]
    request(http, "/plans/" + pid + "/approve", body={})
    return {"plan_id": pid}


@pytest.mark.parametrize("mongo", [False, True])
def test_concurrent_replay(service, monkeypatch, mongo):
    http, db = service
    if mongo:
        uri = os.getenv("TEST_MONGODB_URI", "")
        if not uri.startswith("mongodb://127.0.0.1:"):
            pytest.skip("requires loopback MongoDB")
        client = MongoClient(uri, tz_aware=True)
        db = client["iptv_cli_test_" + secrets.token_hex(12)]
        monkeypatch.setattr(main, "database", db)
    try:
        token = pair(http, "subscribe")["token"]
        body = approved(http, token)

        def apply(_):
            return request(http, "/subscriptions/apply", token, body)["subscription_id"]

        with ThreadPoolExecutor(max_workers=6) as pool:
            ids = set(pool.map(apply, range(12)))
        assert len(ids) == 1
        assert len(list(db.subscriptions.find({}))) == 1
        request(http, "/subscriptions/apply", token, approved(http, token), 409)
        db.subscriptions.delete_one({"_id": ObjectId(next(iter(ids)))})
        assert apply(0) in ids and not list(db.subscriptions.find({}))
    finally:
        if mongo:
            client.drop_database(db.name)
            client.close()


def test_ambiguous_timeout(service, monkeypatch):
    http, db = service
    token = pair(http, "subscribe")["token"]
    body = approved(http, token)
    insert = db.subscriptions.insert_one

    def timeout(row):
        insert(row)
        raise NetworkTimeout("sensitive driver message")

    monkeypatch.setattr(db.subscriptions, "insert_one", timeout)
    assert request(http, "/subscriptions/apply", token, body, 503) == "service_unavailable"
    result = request(http, "/subscriptions/apply", token, body)
    assert list(db.subscriptions.rows) == [ObjectId(result["subscription_id"])]


def test_read_content_and_redaction(service):
    http, db = service
    token = pair(http, "read", "content", "subscribe")["token"]
    rid, sid = ObjectId(), ObjectId()
    leak = "https://example.invalid/private"
    row = {
        "_id": rid,
        "title": "demo",
        "start_time": cli_api.now(),
        "channel_id": "demo",
        "file_path": leak,
        "secret": leak,
    }
    cursor = db.epg_programs.find.return_value.sort.return_value
    cursor.skip.return_value.limit.return_value = [row, row]
    cursor.limit.return_value = [row] * 11
    assert preview(http, token)["truncated"]
    data = request(http, "/epg/search?q=demo&limit=1", token)
    assert invoke(http, token, "epg.search", {"q": "demo", "limit": 1}) == data
    assert data["next_offset"] == 1 and leak not in str(data)
    assert data["items"][0]["start_time"].endswith("+00:00")
    request(http, "/epg/search?q=demo&limit=0", token, status=422)
    cursor.skip.return_value.limit.return_value = []
    assert request(http, "/epg/search?q=none", token) == {"items": [], "next_offset": None}
    row.update(status="summarized", partial=True, capture_error=leak)
    db.recordings.find.return_value.sort.return_value.skip.return_value.limit.return_value = [row]
    db.summaries.find.return_value.sort.return_value = [{"_id": sid, "recording_id": rid}]
    recordings = request(http, "/recordings?status=summarized", token)
    assert recordings["items"][0]["partial"] is True
    assert recordings["items"][0]["status"] == "summarized"
    assert recordings["items"][0]["summary_id"] == str(sid) and leak not in str(recordings)
    db.recordings.find.assert_called_once_with({"status": "summarized"})
    assert invoke(http, token, "recordings.list", {"status": "summarized"}) == recordings
    db.summaries.find_one.return_value = {
        **row,
        "recording_id": rid,
        "summary_text": "demo",
        "key_points": [leak, {"url": leak}],
        "evidence": [{"media_start": 3, "quote": token, "url": leak}],
    }
    summary = request(http, "/summaries/" + str(sid), token)
    assert leak not in str(summary) and token not in str(summary)
    assert invoke(http, token, "summaries.show", {"id": str(sid)}) == summary
    assert summary["evidence"][0]["media_start"] == 3
    db.summaries.find_one.return_value = None
    request(http, "/summaries/" + str(sid), token, status=404)
    path = "/recordings/" + str(rid) + "/transcript"
    db.transcripts.find_one.return_value = {
        "segments": [
            {"start": 1, "end": 2, "text": "demo", "original_text": leak, "media_start": 4}
        ]
    }
    data = request(http, path, token)
    assert leak not in str(data) and data["items"][0]["media_start"] == 4
    assert invoke(http, token, "transcripts.show", {"id": str(rid)}) == data
    assert data == request(http, path, token)
    db.transcripts.find_one.return_value = {"segments": []}
    assert request(http, path, token)["items"] == []
    db.transcripts.find_one.return_value = None
    request(http, path, token, status=404)


def invoke(http, token, key, params, status=200):
    return request(http, "/call", token, {"id": key, "input": params}, status)


def test_manifest_channels(service, monkeypatch):
    http, db = service
    info = pair(http, "read")
    token = info["token"]
    manifest = request(http, "/manifest", token)
    assert manifest["protocol_version"] == 1
    entries = manifest["capabilities"]
    assert [e["id"] for e in entries] == ["channels.list", "epg.search", "recordings.list"]
    assert all(e["scope"] == e["risk"] == "read" for e in entries)
    for entry in (
        request(http, "/manifest", pair(http, "subscribe", "content")["token"])["capabilities"]
        + entries
    ):
        assert set(entry) == {"id", "description", "scope", "risk", "inputSchema", "outputSchema"}
        assert entry["description"] and entry["inputSchema"]["additionalProperties"] is False
        assert entry["outputSchema"]["type"] == "object"
        assert entry["risk"] == ("write" if entry["scope"] == "subscribe" else "read")
    cursor = db.channels.find.return_value.sort.return_value
    cursor.skip.return_value.limit.return_value = [
        {"channel_id": "demo", "name_override": "Demo", "secret": token},
        {"channel_id": token, "name": "https://example.invalid/private"},
        {"channel_id": "extra"},
    ]
    assert invoke(http, token, "channels.list", {"limit": 2, "offset": 3}) == {
        "items": [
            {"channel_id": "demo", "name": "Demo"},
            {"channel_id": None, "name": "[redacted]"},
        ],
        "next_offset": 5,
    }
    cursor.skip.assert_called_once_with(3)
    cursor.skip.return_value.limit.assert_called_once_with(3)
    cursor.skip.return_value.limit.return_value = []
    assert invoke(http, token, "channels.list", {}) == {"items": [], "next_offset": None}
    for params in [{"limit": True}, {"limit": "1"}, {"offset": -1}, {"limit": 101}, {"url": token}]:
        invoke(http, token, "channels.list", params, 422)
    for body in [
        {"id": "channels.list"},
        {"id": "channels.list", "input": []},
        {"id": "channels.list", "input": {}, "path": "/tokens"},
    ]:
        request(http, "/call", token, body, 422)
    invoke(http, token, "/tokens", {}, 422)
    invoke(http, token, "plans.approve", {}, 404)
    invoke(http, token, "subscriptions.preview", {"keyword": "demo"}, 403)
    invoke(http, token, "summaries.show", {}, 403)
    invoke(http, None, "channels.list", {}, 403)
    request(http, "/manifest", status=403)
    request(http, "/tokens/" + info["id"], method="DELETE")
    for status in (401, 404):
        request(http, "/manifest", token, status=status)
        invoke(http, token, "channels.list", {}, status)
        monkeypatch.delenv("CLI_API_ENABLED", raising=False)


def test_manifest_plan(service):
    http, db = service
    token = pair(http, "subscribe")["token"]
    entries = request(http, "/manifest", token)["capabilities"]
    assert [e["id"] for e in entries] == ["subscriptions.preview", "subscriptions.apply"]
    invoke(http, token, "channels.list", {}, 403)
    invoke(http, token, "subscriptions.preview", {"keyword": "demo", "push_enabled": 0}, 422)
    plan = invoke(http, token, "subscriptions.preview", {"keyword": "demo"})
    assert plan["parameters"]["push_enabled"] is False
    pid = plan["plan_id"]
    params = {"plan_id": pid}
    assert invoke(http, token, "subscriptions.apply", params, 409) == "approval_required"
    assert not db.subscriptions.rows
    request(http, "/plans/" + pid + "/approve", body={})
    invoke(http, pair(http, "subscribe")["token"], "subscriptions.apply", params, 404)
    invoke(http, token, "subscriptions.apply", {**params, "approved": True}, 422)
    for _ in range(2):
        assert invoke(http, token, "subscriptions.apply", params) == {"subscription_id": pid}
    assert list(db.subscriptions.rows) == [ObjectId(pid)]
