"""Managed Mongo settings with environment fallbacks."""

import os

from iptv_pilot.llm import providers
from iptv_pilot.settings import catalog, store
from iptv_pilot.settings.catalog import load_llm, public_llm, save_llm


class FakeCollection:
    def __init__(self, rows=None):
        self.rows = list(rows or [])

    def find_one(self, query, *_args, **_kwargs):
        for row in self.rows:
            if all(row.get(key) == value for key, value in query.items()):
                return row
        return None

    def update_one(self, query, update, upsert=False):
        row = self.find_one(query)
        if row is None:
            if not upsert:
                return type("Result", (), {"matched_count": 0})()
            row = dict(query)
            self.rows.append(row)
        row.update(update.get("$set", {}))
        return type("Result", (), {"matched_count": 1})()


class FakeDatabase:
    def __init__(self, settings=None):
        self.settings = FakeCollection(settings)


def test_llm_falls_back_to_env(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "custom")
    monkeypatch.setenv("LLM_MODEL", "from-env")
    monkeypatch.setenv("LLM_API_KEY", "env-key")
    config = load_llm(FakeDatabase())
    assert config["provider"] == "custom"
    assert config["model"] == "from-env"
    assert config["api_key"] == "env-key"


def test_llm_database_overrides_and_hides_secrets(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setenv("LLM_MODEL", "env-model")
    database = FakeDatabase()
    save_llm(database, {
        "provider": "custom",
        "model": "saved-model",
        "api_key": "secret",
        "reasoning_effort": "low",
        "timeout_seconds": 120,
    })
    config = load_llm(database)
    assert config["provider"] == "custom"
    assert config["model"] == "saved-model"
    assert config["api_key"] == "secret"
    assert config["reasoning_effort"] == "low"
    public = public_llm(database)
    assert "api_key" not in public
    assert public["has_api_key"] is True


def test_llm_blank_secret_keeps_stored(monkeypatch):
    database = FakeDatabase()
    save_llm(database, {"provider": "custom", "model": "m", "api_key": "kept"})
    save_llm(database, {"provider": "custom", "model": "m2", "api_key": ""})
    assert load_llm(database)["api_key"] == "kept"
    assert load_llm(database)["model"] == "m2"


def test_create_provider_reads_managed_settings(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    database = FakeDatabase()
    save_llm(database, {
        "provider": "custom",
        "model": "managed-model",
        "api_key": "managed-key",
        "base_url": "https://llm.example/v1",
        "reasoning_effort": "minimal",
    })
    provider = providers.create_provider(database)
    assert provider.model == "managed-model"
    assert provider.reasoning_effort == "minimal"


def test_all_sections_round_trip(monkeypatch):
    database = FakeDatabase()
    secrets = {
        "llm": catalog.LLM_SECRETS,
        "push_runtime": catalog.PUSH_RUNTIME_SECRETS,
    }
    for name, (load, save, public) in catalog.SECTIONS.items():
        current = load(None)
        saved = save(database, current)
        assert load(database) == saved
        payload = public(database)
        assert isinstance(payload, dict)
        for key in current:
            if key in secrets.get(name, set()):
                assert f"has_{key}" in payload
                assert key not in payload
            else:
                assert key in payload


def test_outbound_proxy_overrides_process_env(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://env-proxy:1")
    monkeypatch.setenv("HTTPS_PROXY", "http://env-proxy:1")
    monkeypatch.setenv("NO_PROXY", "localhost")
    database = FakeDatabase()
    catalog.save_outbound_proxy(database, {
        "http_proxy": "http://saved-proxy:9",
        "https_proxy": "http://saved-proxy:9",
        "no_proxy": "mongodb,mongot",
    })
    applied = catalog.apply_outbound_proxy(database)
    assert applied["http_proxy"] == "http://saved-proxy:9"
    assert os.environ["HTTPS_PROXY"] == "http://saved-proxy:9"
    assert os.environ["NO_PROXY"] == "mongodb,mongot"
    catalog.save_outbound_proxy(database, {"http_proxy": "", "https_proxy": "", "no_proxy": "localhost"})
    catalog.apply_outbound_proxy(database)
    assert "HTTP_PROXY" not in os.environ
    assert os.environ["NO_PROXY"] == "localhost"


def test_merge_secrets_helper():
    merged = store.merge_secrets(
        {"token": "", "name": "new"},
        {"token": "stored"},
        {"token": "env", "name": "base"},
        {"token"},
    )
    assert merged["token"] == "stored"
    assert merged["name"] == "new"
