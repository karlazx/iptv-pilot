"""Manual acceptance on a clean GitHub-hosted VM. No user data or service credentials."""

import gzip
import hashlib
import json
import os
import platform
import re
import subprocess
import tarfile
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from scripts.package_portable import BUNDLE_FILES, build_bundle, verify_bundle_dir

REPO = "karlazx/iptv-pilot"
IMAGE = "ghcr.io/" + REPO
OLD = "0.1.0"
OLD_SHA = "c77d3be2b0b36d83b8d37caaa936c6c0601f5a9a"
TARGET = "0.2.0-rc.6"
PROJECT = "iptv-pilot-portable"
ENV = Path(".env.portable.local")
BASE = "http://127.0.0.1:5190"
COMPOSE = ("docker", "compose", "-p", PROJECT, "--env-file", str(ENV),
           "-f", "docker-compose.yml", "-f", "docker-compose.portable.yml")


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def run(*args):
    # Keep launcher output, Compose configuration and credentials out of job logs.
    try:
        return subprocess.run(args, check=True, capture_output=True, timeout=420).stdout.strip()
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        raise SystemExit(f"Command failed or timed out: {args[0]} {args[1]}") from None


def download(url):
    with urlopen(url, timeout=45) as response:
        data = response.read(2_000_001)
        require(len(data) <= 2_000_000, "Oversized release response")
        return data


def release_bundle(root, tag, revision):
    require(tag == "v" + TARGET and re.fullmatch("[0-9a-f]{40}", revision), "Invalid release")
    for version, sha in [(OLD, OLD_SHA), (TARGET, revision)]:
        ref = f"refs/tags/v{version}^{{commit}}"
        require(run("git", "rev-parse", "--verify", ref).decode() == sha, "Tag mismatch")
        run("git", "merge-base", "--is-ancestor", sha, "HEAD")

    release = json.loads(download(f"https://api.github.com/repos/{REPO}/releases/tags/{tag}"))
    require(
        release["tag_name"] == tag and release["prerelease"] and not release["draft"],
        "Expected a published candidate",
    )

    def asset(name):
        url = f"https://github.com/{REPO}/releases/download/{tag}/{name}"
        (entry,) = [a for a in release["assets"] if a["name"] == name]
        require(entry["browser_download_url"] == url and entry["state"] == "uploaded", "Wrong asset")
        data = download(url)
        require(entry["digest"] == "sha256:" + hashlib.sha256(data).hexdigest(), "Digest mismatch")
        return data

    name = f"iptv-pilot-portable-{TARGET}.tar.gz"
    archive = asset(name)
    sums = asset("SHA256SUMS.txt").decode().splitlines()
    require(
        [s for s in sums if s.endswith(name)] == [hashlib.sha256(archive).hexdigest() + "  " + name],
        "Invalid portable checksum",
    )

    # Compare the entire deterministic tar stream before extracting any downloaded file.
    for path, _ in BUNDLE_FILES:
        dest = root / "source" / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(subprocess.check_output(["git", "show", f"{revision}:{path}"], timeout=15))
    rebuilt = build_bundle(version=TARGET, source_root=root / "source", output_dir=root / "expected")
    require(
        gzip.decompress(archive) == gzip.decompress(rebuilt["tar_gz"].read_bytes()),
        "Archive differs from tagged sources",
    )
    path = root / name
    path.write_bytes(archive)
    return path


def api(path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = Request(BASE + path, data, {"Content-Type": "application/json"})
    with urlopen(req, timeout=15) as response:
        return json.load(response)


def check_version(version):
    print("Checking running services", version)
    for service in ("web", "recorder", "encoder", "background"):
        cid = run(*COMPOSE, "ps", "-q", "--status", "running", service)
        require(
            cid and run("docker", "inspect", "-f", "{{.Config.Image}}", cid).decode() == f"{IMAGE}:{version}",
            f"Wrong or stopped service: {service}",
        )
    require(api("/openapi.json")["info"]["version"] == version, "Wrong running version")
    if version == TARGET:
        try:
            api("/api/cli/v1/capabilities")
        except HTTPError as exc:
            require(
                exc.code == 404 and json.load(exc)["error"]["code"] == "not_found", "Unexpected CLI response"
            )
        else:
            raise SystemExit("CLI unexpectedly enabled")


def record():
    print("Recording synthetic HLS")
    # Only one local synthetic HLS generator, with no host port.
    stream = "http://demo-streams:8099/demo-tech-live/index.m3u8"
    generator = "import scripts.demo_stream as d; d.DEMO_STREAMS=d.DEMO_STREAMS[:1]; d.main()"
    container = run("docker", "run", "-d", "--network", PROJECT + "_iptv", "--name", "demo-streams",
                    IMAGE + ":" + TARGET, "python", "-c", generator)
    try:
        # Probe from the recorder, not from a published port.
        probe = f"import urllib.request; print(urllib.request.urlopen('{stream}', timeout=2).read())"
        for _ in range(30):
            result = subprocess.run((*COMPOSE, "exec", "-T", "recorder", "python", "-c", probe),
                                    capture_output=True, timeout=10)
            if result.returncode == 0 and b"#EXTINF" in result.stdout:
                break
            time.sleep(1)
        else:
            raise SystemExit("Synthetic HLS unavailable")
        api("/api/channels", dict(channel_id="test", name="Synthetic", m3u_url=stream))
        item = api(
            "/api/recordings/manual",
            dict(
                channel_id="test",
                duration_sec=35,
                program_title="Synthetic",
                asr_enabled=False,
                live_asr_enabled=False,
                llm_enabled=False,
                push_enabled=False,
            ),
        )
        rid = item["_id"]
        for _ in range(60):
            row = api("/api/recordings/" + rid)["recording"]
            if row["status"] == "completed":
                require(
                    row["capture_state"] == "completed" and row["duration_sec"] >= 10, "Incomplete recording"
                )
                return api("/api/bookmarks", dict(item_type="recording", item_id=rid, note="keep"))
            time.sleep(2)
        raise SystemExit("Recording did not complete")
    finally:
        run("docker", "rm", "-f", container)


def playback(mark):
    print("Checking bookmark and playback seek")
    rid = mark["item_id"]
    require(re.fullmatch("[0-9a-f]{24}", rid), "Invalid recording ID")
    require(mark in api("/api/bookmarks"), "Bookmark changed")
    require(any(c["channel_id"] == "test" for c in api("/api/channels")), "Missing channel")
    path = f"/api/recordings/{rid}/play"
    with urlopen(Request(BASE + path, headers={"Range": "bytes=4096-5119"}), timeout=90) as response:
        require(
            response.status == 206
            and response.headers["Content-Range"].startswith("bytes 4096-5119/")
            and len(response.read(1025)) == 1024,
            "Range seek failed",
        )
    ffmpeg = run(*COMPOSE, "exec", "-T", "web", "python", "-c",
                 "import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())")
    frame = run(*COMPOSE, "exec", "-T", "web", ffmpeg, "-v", "error", "-ss", "5",
                "-i", "http://localhost:8080" + path, "-frames:v", "1", "-f", "image2pipe",
                "-vcodec", "mjpeg", "-")
    require(frame.startswith(b"\xff\xd8"), "Cannot decode frame at five seconds")


def launch(*args):
    print("Lite:", *args)
    run("./iptv-pilot.sh", "--mode", "lite", *args)


def scenario(archive, version):
    # Separate bundle roots and fresh Compose volumes for each scenario.
    directory = archive.parent / version
    directory.mkdir()
    with tarfile.open(archive) as package:
        package.extractall(directory, filter="data")
    os.chdir(directory / f"iptv-pilot-portable-{TARGET}")
    verify_bundle_dir(Path.cwd())
    launch("config")
    if version == OLD:
        # No 0.1.0 portable bundle. Exercise its images under the candidate launcher.
        ENV.write_text(
            ENV.read_text()
            .replace(f"APP_TAG={TARGET}", f"APP_TAG={OLD}")
            .replace(f"IPTV_PILOT_AI_TAG={TARGET}-ai", f"IPTV_PILOT_AI_TAG={OLD}-ai")
            .replace("ASR_CPU_THREADS=2", "ASR_CPU_THREADS=1")
        )
    services = json.loads(run(*COMPOSE, "config", "--format", "json"))["services"]
    ports = [
        (key, p["host_ip"], p["published"])
        for key, service in services.items()
        for p in service.get("ports", [])
    ]
    require(ports == [("web", "127.0.0.1", "5190")], "Unexpected port exposure")
    require(services["web"]["environment"]["CLI_API_ENABLED"] == "0", "Unsafe CLI default")
    launch("start")
    check_version(version)
    saved = ENV.read_text()
    require(f"APP_TAG={version}" in saved.splitlines(), "Wrong saved image tag")
    if version == OLD:
        require("ASR_CPU_THREADS=1" in saved.splitlines(), "Custom setting absent")
    mark = record()
    playback(mark)
    if version == OLD:
        launch("upgrade", TARGET)
        check_version(TARGET)
        require(
            ENV.read_text()
            == saved.replace("APP_TAG=" + OLD, "APP_TAG=" + TARGET).replace(
                "IPTV_PILOT_AI_TAG=" + OLD, "IPTV_PILOT_AI_TAG=" + TARGET
            ),
            "Config drift",
        )
        playback(mark)
        launch("rollback", "latest", "--confirm-downgrade")
    else:
        launch("stop")
        launch("start")
    check_version(version)
    require(ENV.read_text() == saved, "Config changed after restart or rollback")
    playback(mark)
    run(*COMPOSE, "down", "--volumes")


def main():
    env = os.environ
    require(
        env.get("HOST_TYPE") == "github-hosted"
        and env.get("GITHUB_REPOSITORY") == REPO
        and env.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
        and env.get("GITHUB_REF") == "refs/heads/main"
        and platform.system() == "Linux"
        and platform.machine() == "x86_64",
        "Requires disposable hosted Linux x86-64 runner on main",
    )
    os.umask(0o077)
    require(not env.get("DOCKER_HOST") and not env.get("DOCKER_CONTEXT"), "Local Docker only")
    root = Path(tempfile.mkdtemp(dir=env["RUNNER_TEMP"]))
    revision = env["RELEASE_SHA"]
    print("Verifying release assets against tagged sources")
    archive = release_bundle(root, env["RELEASE_TAG"], revision)
    require(
        not run("docker", "ps", "-aq") and not run("docker", "volume", "ls", "-q"),
        "Expected an empty Docker host",
    )
    for version, sha in [(TARGET, revision), (OLD, OLD_SHA)]:
        image = IMAGE + ":" + version
        run("docker", "pull", "--platform", "linux/amd64", image)
        labels = json.loads(run("docker", "image", "inspect", image))[0]["Config"]["Labels"]
        require(
            labels["org.opencontainers.image.revision"] == sha
            and labels["org.opencontainers.image.source"] == "https://github.com/" + REPO,
            "Unexpected image provenance",
        )
    for version in (TARGET, OLD):
        print("Testing", version)
        scenario(archive, version)
    print("Fresh install, restart, image upgrade and rollback passed")


if __name__ == "__main__":
    main()
