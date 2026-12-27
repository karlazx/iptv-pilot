"""Unit tests for Web UI i18n assets, extension metadata, and English demo bundle."""

from __future__ import annotations

import re
from pathlib import Path

from iptv_pilot.extensions import ExtensionHost

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "iptv_pilot" / "web" / "static"


def test_index_html_loads_i18n_before_pages_and_app():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    zh_pos = html.index("/static/locales/zh-CN.js")
    en_pos = html.index("/static/locales/en.js")
    rt_pos = html.index("/static/i18n.js")
    first_page_pos = html.index("/static/pages/")
    app_pos = html.index("/static/app.js")
    assert zh_pos < rt_pos < first_page_pos < app_pos
    assert en_pos < rt_pos < first_page_pos < app_pos
    assert 'id="lang-switcher"' in html
    assert 'data-set-locale="zh-CN"' in html
    assert 'data-set-locale="en"' in html


def test_pyproject_includes_pages_and_locales_package_data():
    toml_text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '"static/pages/*"' in toml_text
    assert '"static/locales/*"' in toml_text


def test_extension_add_page_supports_optional_i18n_metadata():
    import tests.fixtures.sample_extension as sample

    host = ExtensionHost()
    host.add_page(
        sample,
        page_id="sample-i18n",
        title="Sample",
        route="sample-i18n",
        static_dir=Path(sample.__file__).with_name("static"),
        title_key="sample.title",
        eyebrow_key="sample.eyebrow",
        titles={"zh-CN": "示例扩展", "en": "Sample Extension"},
        eyebrows={"zh-CN": "扩展", "en": "Extension"},
    )
    public = host.public_pages()[0]
    assert public["title_key"] == "sample.title"
    assert public["eyebrow_key"] == "sample.eyebrow"
    assert public["titles"]["en"] == "Sample Extension"
    assert public["eyebrows"]["zh-CN"] == "扩展"
    assert "static_dir" not in public


def test_english_demo_overlay_and_sample_m3u_are_generic():
    compose_en = (ROOT / "docker-compose.demo.en.yml").read_text(encoding="utf-8")
    assert "DEMO_LOCALE: en" in compose_en
    assert "127.0.0.1:" in compose_en
    assert "ports: !override" in compose_en

    m3u_path = ROOT / "docs" / "samples" / "demo-synthetic-en.m3u"
    m3u = m3u_path.read_text(encoding="utf-8")
    assert m3u.startswith("#EXTM3U\n")
    assert "http://demo-streams:8099/demo-tech-live/index.m3u8" in m3u
    assert 'catchup="append"' in m3u
    for forbidden in ("cctv", "192.168.", "10.0.", "6v1.cn", "udpxy"):
        assert forbidden not in m3u.lower()


def test_i18n_docs_document_public_api_and_demo():
    i18n_doc = (ROOT / "docs" / "web-i18n.md").read_text(encoding="utf-8")
    for symbol in (
        "window.IPTVI18n",
        "registerMessages",
        "validateCatalogs",
        "translateTree",
        "iptv:locale-change",
        "ExtensionHost.add_page",
    ):
        assert symbol in i18n_doc

    demo_doc = (ROOT / "docs" / "demo-en.md").read_text(encoding="utf-8")
    assert "docker-compose.demo.en.yml" in demo_doc
    assert "docs/samples/demo-synthetic-en.m3u" in demo_doc


def test_static_js_and_html_contain_no_local_paths():
    pattern = re.compile(r"[A-Za-z]:\\\\ai_projects|[A-Za-z]:/ai_projects|C:\\\\Users", re.IGNORECASE)
    for target in (STATIC, ROOT / "docs" / "web-i18n.md", ROOT / "docs" / "demo-en.md"):
        files = [target] if target.is_file() else [p for p in target.rglob("*") if p.is_file()]
        for file_path in files:
            if file_path.suffix in {".js", ".html", ".css", ".md"}:
                text = file_path.read_text(encoding="utf-8")
                assert not pattern.search(text), f"Unexpected local path in {file_path}"
