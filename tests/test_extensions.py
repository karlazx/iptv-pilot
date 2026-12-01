from pathlib import Path

import pytest

from iptv_pilot.extensions import ExtensionHost, load_host
from iptv_pilot.settings.catalog import SECTIONS


def test_core_has_no_extension_pages(monkeypatch):
    monkeypatch.delenv("IPTV_PILOT_EXTENSIONS", raising=False)
    host = load_host(force=True)
    assert host.public_pages() == []
    assert host.routers == []
    assert host.workers == []


def test_sample_extension_registers_hooks(monkeypatch):
    monkeypatch.setenv("IPTV_PILOT_EXTENSIONS", "tests.fixtures.sample_extension")
    host = load_host(force=True)
    try:
        assert host.public_pages()[0]["route"] == "sample"
        assert "static_dir" not in host.public_pages()[0]
        assert host.routers[0].routes
        assert host.workers[0][0] == "sample-tick"
        assert SECTIONS["sample_extension"][2](None)["enabled"] is True
    finally:
        SECTIONS.pop("sample_extension", None)
        monkeypatch.delenv("IPTV_PILOT_EXTENSIONS", raising=False)
        load_host(force=True)


def test_page_static_dir_must_stay_inside_the_extension():
    import tests.fixtures.sample_extension as sample

    host = ExtensionHost()
    with pytest.raises(ValueError):
        host.add_page(sample, page_id="sample", title="Sample", route="sample", static_dir=Path("/"))
