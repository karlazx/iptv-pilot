"""Validate the Finder entry point with real Compose, without starting a daemon."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("demo", [False, True])
def test_mac_config(tmp_path, demo):
    if not shutil.which("docker") or subprocess.run(
        ["docker", "compose", "version"], capture_output=True
    ).returncode:
        pytest.skip("Docker Compose is required")
    # An existing NAS configuration must not be reused or overwritten.
    project = tmp_path / "project with spaces"
    project.mkdir()
    (project / ".env").write_text("COMPOSE_PROFILES=split\n")
    files = ["docker-compose.yml"]
    if demo:
        files.append("docker-compose.demo.yml")
    files.append("docker-compose.macos.yml")
    for filename in ["mac.command", *files]:
        shutil.copy2(ROOT / filename, project)
    command = ["./mac.command", *(["demo"] if demo else []), "config"]
    env = {"HOME": os.environ["HOME"], "PATH": os.environ["PATH"]}
    envfile = project / (".env.mac-demo.local" if demo else ".env.mac.local")
    for _ in range(2):
        previous = envfile.read_bytes() if envfile.exists() else None
        result = subprocess.run(command, cwd=project, env=env, capture_output=True, text=True, check=True)
        if previous:
            assert envfile.read_bytes() == previous
    assert (project / ".env").read_text() == "COMPOSE_PROFILES=split\n"
    assert envfile.stat().st_mode & 0o077 == 0
    args = ["docker", "compose", "--env-file", envfile.name]
    for filename in files:
        args.extend(["-f", filename])
    config = json.loads(subprocess.check_output(
        [*args, "config", "--format", "json"], cwd=project, env=env
    ))
    services = config["services"]
    assert set(result.stdout.splitlines()) == set(services)
    assert all(not svc.get("devices") for svc in services.values())
    assert all(not svc.get("ports") for k, svc in services.items() if k != "web")
    port, = services["web"]["ports"]
    assert port["host_ip"] == "127.0.0.1"
    assert str(port["published"]) == ("5191" if demo else "5190")
    assert services["web"]["image"] == "iptv-pilot-mac:local"
    assert services["web"]["platform"] == "linux/arm64"
    for name in {"web", "recorder", "encoder", "background"} & services.keys():
        assert services[name]["build"]["args"]["INSTALL_SYSTEM_FFMPEG"] == "1"
        assert services[name]["environment"]["FFMPEG_BIN"] == "/usr/bin/ffmpeg"
    assert services["mongodb"]["platform"] == "linux/arm64"
    assert any(v["type"] == "volume" and v["target"] == "/data/db"
               for v in services["mongodb"]["volumes"])
    password = services["mongo-init"]["environment"]["IPTV_DB_PASSWORD"]
    assert len(password) == 48 and password not in result.stdout
    assert password in services["web"]["environment"]["MONGODB_URI"]
    for service in services.values():
        for mount in service.get("volumes", []):
            assert not mount["source"].startswith("/nas/")
    if demo:
        assert {"demo-streams", "demo-seed"} <= services.keys()
        assert "asr" not in services and "background" not in services
        assert services["demo-seed"]["image"] == services["web"]["image"]
    else:
        assert {"asr", "background", "encoder", "recorder"} <= services.keys()
        assert "demo-seed" not in services
        assert services["asr"]["environment"]["ASR_BACKEND"] == "sherpa_sensevoice"
        assert services["asr"]["environment"]["ASR_DEVICE"] == "cpu"
        assert services["asr"]["environment"]["EMBEDDING_BACKEND"] == "none"
