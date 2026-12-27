"""Unit tests for Web UI i18n assets, extension metadata, and English demo bundle."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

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


def _load_compose_yaml(path: Path) -> dict:
    class _ComposeLoader(yaml.SafeLoader):
        pass

    _ComposeLoader.add_constructor("!override", lambda loader, node: loader.construct_sequence(node))
    _ComposeLoader.add_constructor("!reset", lambda loader, node: loader.construct_sequence(node))
    return yaml.load(path.read_text(encoding="utf-8"), Loader=_ComposeLoader)


def _parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def test_english_demo_overlay_and_sample_m3u_are_generic():
    base_compose = _load_compose_yaml(ROOT / "docker-compose.yml")
    en_compose = _load_compose_yaml(ROOT / "docker-compose.demo.en.yml")
    assert base_compose["name"] == "iptv-pilot"
    assert en_compose["name"] == "iptv-pilot-demo-en"
    assert en_compose["name"] != base_compose["name"]

    services = en_compose["services"]
    web_ports = services["web"]["ports"]
    assert web_ports == ["127.0.0.1:${DEMO_EN_WEB_PORT:-5192}:8080"]
    assert all("5190" not in str(p) for p in web_ports)

    background = services["background"]
    assert background["profiles"] == []
    assert background["environment"]["RUNTIME_PROFILES"] == "compact"
    bg_jobs = {j.strip() for j in background["environment"]["BACKGROUND_JOBS"].split(",")}
    assert "scheduler" in bg_jobs
    assert "epg-engine" not in bg_jobs
    assert "demo-seed" in background["depends_on"]

    expected_image = "${DEMO_EN_IMAGE:-iptv-pilot-demo-en}:${DEMO_EN_TAG:-local}"
    for name in ("demo-streams", "demo-seed", "web", "recorder", "encoder", "background"):
        assert services[name]["image"] == expected_image
        assert services[name]["build"]["args"]["INSTALL_AI_DEPS"] == 0

    assert services["demo-seed"]["environment"]["DEMO_LOCALE"] == "en"
    assert "--locale" in services["demo-seed"]["command"]
    assert "en" in services["demo-seed"]["command"]

    assert services["mongo-init"]["environment"]["MONGODB_DATABASE"] == "iptv_pilot_demo_en"
    for name in ("demo-seed", "web", "recorder", "encoder", "background"):
        env = services[name]["environment"]
        assert env["MONGODB_DATABASE"] == "iptv_pilot_demo_en"
        assert env["LLM_PROVIDER"] == "mock"
        assert env["LLM_API_KEY"] == ""
        assert env["ARK_API_KEY"] == ""
        assert env["OPENAI_API_KEY"] == ""
        assert env["PUSH_PROVIDER"] == "none"
        assert env["SMTP_HOST"] == ""
        assert env["SMTP_PASSWORD"] == ""
        assert env["COZE_API_TOKEN"] == ""
        assert env["WEB_API_TOKEN"] == ""

    demo_env = _parse_env_file(ROOT / "config" / "demo-en.env")
    assert demo_env == {
        "COMPOSE_PROFILES": "compact",
        "DEMO_EN_WEB_PORT": "5192",
        "DEMO_EN_IMAGE": "iptv-pilot-demo-en",
        "DEMO_EN_TAG": "local",
        "DEMO_EN_TZ": "UTC",
    }

    m3u_path = ROOT / "docs" / "samples" / "demo-synthetic-en.m3u"
    m3u = m3u_path.read_text(encoding="utf-8")
    assert m3u.startswith("#EXTM3U\n")
    assert "http://demo-streams:8099/demo-tech-live/index.m3u8" in m3u
    assert 'catchup="append"' in m3u
    for forbidden in ("cctv", "192.168.", "10.0.", "6v1.cn", "udpxy"):
        assert forbidden not in m3u.lower()


def test_english_demo_docs_use_consistent_isolated_commands():
    demo_doc = (ROOT / "docs" / "demo-en.md").read_text(encoding="utf-8")
    assert "5190" not in demo_doc
    assert "127.0.0.1:5192" in demo_doc
    required_prefix = (
        "COMPOSE_PROFILES=compact docker compose -p iptv-pilot-demo-en "
        "--env-file config/demo-en.env -f docker-compose.yml "
        "-f docker-compose.demo.yml -f docker-compose.demo.en.yml"
    )
    compose_lines = [line.strip() for line in demo_doc.splitlines() if "docker compose" in line]
    assert len(compose_lines) >= 6
    for line in compose_lines:
        assert line.startswith(required_prefix), f"Inconsistent compose command in docs/demo-en.md: {line}"


def test_static_asset_cache_versions_are_explicit_and_bumped():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    refs = re.findall(r'(?:href|src)="(/static/[^"]+)"', html)
    assert refs
    ref_map: dict[str, str] = {}
    for ref in refs:
        assert "?v=" in ref, f"Missing ?v= cache-buster on {ref}"
        path_part, version_part = ref.split("?v=", 1)
        ref_map[path_part] = version_part

    assert ref_map["/static/viewport.js"] == "1"
    assert ref_map["/static/app.css"] == "18"
    assert ref_map["/static/app.js"] == "37"
    assert ref_map["/static/i18n.js"] == "1"
    assert ref_map["/static/locales/zh-CN.js"] == "2"
    assert ref_map["/static/locales/en.js"] == "2"

    base_versions = {
        "/static/pages/watch.js": 8,
        "/static/pages/status.js": 5,
        "/static/pages/epg.js": 3,
        "/static/pages/subscriptions.js": 3,
        "/static/pages/recordings.js": 4,
        "/static/pages/summaries.js": 2,
        "/static/pages/bookmarks.js": 1,
        "/static/pages/channels.js": 1,
        "/static/pages/sources.js": 4,
        "/static/pages/system.js": 5,
    }
    for asset, old_ver in base_versions.items():
        assert int(ref_map[asset]) > old_ver, f"Expected {asset} version > {old_ver}, got {ref_map[asset]}"

    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    match = re.search(r'const PAGE_VERSION = "(\d+)";', app_js)
    assert match is not None
    assert int(match.group(1)) >= 8


def test_english_demo_real_compose_config_if_docker_available(tmp_path: Path):
    if not shutil.which("docker") or subprocess.run(
        ["docker", "compose", "version"], capture_output=True
    ).returncode:
        pytest.skip("Docker Compose is required")

    project = tmp_path / "en-demo-check"
    (project / "config").mkdir(parents=True)
    for rel in (
        "docker-compose.yml",
        "docker-compose.demo.yml",
        "docker-compose.demo.en.yml",
        "config/demo-en.env",
    ):
        shutil.copy2(ROOT / rel, project / rel)

    # Plant a hostile host .env to confirm --env-file isolates the English demo.
    (project / ".env").write_text(
        "COMPOSE_PROFILES=compact,ai\nLLM_API_KEY=sk-host-secret\nWEB_PORT=5190\n",
        encoding="utf-8",
    )
    env = {**os.environ, "COMPOSE_PROFILES": "compact"}
    rendered = json.loads(
        subprocess.check_output(
            [
                "docker",
                "compose",
                "-p",
                "iptv-pilot-demo-en",
                "--env-file",
                "config/demo-en.env",
                "-f",
                "docker-compose.yml",
                "-f",
                "docker-compose.demo.yml",
                "-f",
                "docker-compose.demo.en.yml",
                "config",
                "--format",
                "json",
            ],
            cwd=project,
            env=env,
        )
    )
    assert rendered["name"] == "iptv-pilot-demo-en"
    services = rendered["services"]
    assert "background" in services
    assert "asr" not in services
    assert services["web"]["ports"][0]["host_ip"] == "127.0.0.1"
    assert str(services["web"]["ports"][0]["published"]) == "5192"
    assert services["web"]["environment"]["LLM_API_KEY"] == ""
    assert services["web"]["environment"]["MONGODB_DATABASE"] == "iptv_pilot_demo_en"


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


def test_index_html_mobile_nav_and_viewport_script_contract():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    vp_meta_pos = html.index('<meta name="viewport"')
    vp_script_tag = '<script src="/static/viewport.js?v=1"></script>'
    vp_script_pos = html.index(vp_script_tag)
    css_pos = html.index("/static/app.css")
    assert vp_meta_pos < vp_script_pos < css_pos
    assert "<body>" in html
    assert 'id="mobile-nav-more"' in html
    assert 'id="mobile-nav-drawer"' in html
    assert "data-watch-nav" in html
    assert "data-watch-fallback" in html
    assert not re.search(r"桌面版|移动版|Desktop view|Mobile view", html, re.IGNORECASE)


def test_app_css_mobile_overflow_drawer_and_medium_breakpoint():
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    assert ".detail-stack > *, .settings-layout > *, .split-layout > *, .system-layout > * { min-width: 0; }" in css
    assert re.search(r"\.panel\s*\{[^}]*min-width:\s*0", css)
    assert re.search(r"\.detail-stack\s*\{[^}]*min-width:\s*0", css)
    assert re.search(r"\.data-table-wrap\s*\{[^}]*max-width:\s*100%;[^}]*overflow-x:\s*auto", css)
    assert "@media (min-width: 821px) and (max-width: 1180px)" in css
    assert "width: 196px" in css
    assert "grid-template-columns: 220px minmax(0,1fr)" in css

    drawer_z = re.search(r"\.mobile-drawer-backdrop\s*\{[^}]*z-index:\s*(\d+)", css)
    assert drawer_z is not None
    assert 50 < int(drawer_z.group(1)) < 100

    mobile_block = css.split("@media (max-width: 820px)", 1)[1].split("@media (max-width: 620px)", 1)[0]
    pad_match = re.search(r"body\s*\{\s*padding-bottom:\s*calc\((\d+)px\s*\+\s*env\(safe-area-inset-bottom\)\)", mobile_block)
    assert pad_match is not None and int(pad_match.group(1)) >= 88
    assert ".toast-region" in mobile_block
    assert "env(safe-area-inset-bottom)" in mobile_block


def test_static_js_and_html_contain_no_local_paths():
    pattern = re.compile(r"[A-Za-z]:\\\\ai_projects|[A-Za-z]:/ai_projects|C:\\\\Users", re.IGNORECASE)
    for target in (STATIC, ROOT / "docs" / "web-i18n.md", ROOT / "docs" / "demo-en.md"):
        files = [target] if target.is_file() else [p for p in target.rglob("*") if p.is_file()]
        for file_path in files:
            if file_path.suffix in {".js", ".html", ".css", ".md"}:
                text = file_path.read_text(encoding="utf-8")
                assert not pattern.search(text), f"Unexpected local path in {file_path}"
