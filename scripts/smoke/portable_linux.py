"""Portable acceptance on a clean GitHub-hosted VM. No user data or service credentials."""

import gzip
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from scripts.package_portable import BUNDLE_FILES, build_bundle, verify_bundle_dir

REPO = "karlazx/iptv-pilot"
IMAGE = "ghcr.io/" + REPO
OLD = "0.1.0"
OLD_SHA = "c77d3be2b0b36d83b8d37caaa936c6c0601f5a9a"
# Docker may report the public index or its linux/amd64 manifest.
OLD_DIGESTS = {
    IMAGE + "@sha256:4807f88ef25b3b19da9e6c6acf919bd3bafcdfa07962b8efde6f37db68520ded",
    IMAGE + "@sha256:8fdc1867b8b5edaccdd452599caf5322ca0129beb52b49669dec0a141b9a9d9b",
}
TARGET = "0.2.0-rc.6" if os.getenv("GITHUB_EVENT_NAME") == "pull_request" else "0.2.0-rc.7"
PROJECT = "iptv-pilot-portable"
ENV = Path(".env.portable.local")
BASE = "http://127.0.0.1:5190"
COMPOSE = ("docker", "compose", "-p", PROJECT, "--env-file", str(ENV),
           "-f", "docker-compose.yml", "-f", "docker-compose.portable.yml")


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def run(*args, timeout=420):
    # Keep launcher output, Compose configuration and credentials out of job logs.
    try:
        return subprocess.run(args, check=True, capture_output=True, timeout=timeout).stdout.strip()
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        step = args[len(COMPOSE)] if args[:len(COMPOSE)] == COMPOSE else args[1]
        if args[0] == "./iptv-pilot.sh":
            step = args[3]
            error = exc.stderr or b""
            if b"protect active recordings" in error or b"Active or imminent recordings" in error or (
                b"active recording status" in error
            ):
                step += " (recording guard)"
            elif b"Database backup failed" in error:
                step += " (database backup)"
        reason = f"exit {exc.returncode}" if hasattr(exc, "returncode") else "timeout"
        raise SystemExit(f"{args[0]} {step}: {reason}") from None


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
        entries = [a for a in release["assets"] if a["name"] == name]
        require(len(entries) == 1, f"Missing or duplicate asset: {name}")
        entry = entries[0]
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
    try:
        with urlopen(req, timeout=15) as response:
            return json.load(response)
    except HTTPError as exc:
        if path == "/api/cli/v1/capabilities":
            raise
        route = re.sub(r"/[a-f0-9]{24}$", "/:id", path)
        raise SystemExit(f"{req.get_method()} {route}: HTTP {exc.code}") from None


def check_version(version):
    print("Checking running services", version)
    for service in ("web", "recorder", "encoder", "background"):
        cid = run(*COMPOSE, "ps", "-q", "--status", "running", service)
        require(
            cid and run("docker", "inspect", "-f", "{{.Config.Image}}", cid).decode() == f"{IMAGE}:{version}",
            f"Wrong or stopped service: {service}",
        )
    require(api("/openapi.json")["info"]["version"] == version, "Wrong running version")
    require(run(*COMPOSE, "port", "web", "8080") == b"127.0.0.1:5190", "Unexpected Web binding")
    if version == TARGET:
        try:
            api("/api/cli/v1/capabilities")
        except HTTPError as exc:
            require(
                exc.code == 404 and json.load(exc).get("error", {}).get("code") == "not_found",
                f"Unexpected disabled CLI response (HTTP {exc.code})",
            )
        else:
            raise SystemExit("CLI unexpectedly enabled")


def schedule_recording():
    # Allow a full scheduler tick before the default 60-second pre-roll.
    start = datetime.now(UTC).replace(second=0, microsecond=0) + timedelta(minutes=4)
    rule = dict(time=start.strftime("%H:%M"), weekdays=[start.weekday()], timezone="UTC", duration_sec=60)
    sub = api("/api/subscriptions", dict(
        name="Synthetic", channel_id="test", match_type="channel_schedule", time_rule=rule,
        capture_policy="live_only", post_roll_seconds=60, enabled=True,
        asr_enabled=False, live_asr_enabled=False, llm_enabled=False, push_enabled=False,
    ))
    print("Waiting for scheduled capture at", start.isoformat())
    seen = []
    rid = None
    deadline = time.monotonic() + 480
    while time.monotonic() < deadline:
        matches = [
            r for r in api("/api/recordings")
            if r.get("subscription_id") == sub["_id"]
            and datetime.fromisoformat(r["start_time"]) == start
        ]
        if matches:
            require(len(matches) == 1, "Duplicate scheduled recordings")
            row = matches[0]
            rid = rid or row["_id"]
            require(row["_id"] == rid and row["schedule_kind"] == "channel_schedule"
                    and row["capture_mode"] == "live" and row["channel_id"] == "test",
                    "Wrong recording or schedule window")
            status = row["status"]
            require(status in ("queued", "recording", "completed"), "Scheduled capture failed")
            if not seen or status != seen[-1]:
                print("Scheduled capture", status)
                seen.append(status)
            if status == "completed":
                require(seen == ["queued", "recording", "completed"], "Missing or repeated capture stage")
                return rid
        time.sleep(3)
    raise SystemExit("Scheduled capture timed out: " + (seen[-1] if seen else "never queued"))


def record(network):
    print("Recording synthetic HLS")
    # Only one local synthetic HLS generator, with no host port.
    stream = "http://demo-streams:8099/demo-tech-live/index.m3u8"
    generator = "import scripts.demo_stream as d; d.DEMO_STREAMS=d.DEMO_STREAMS[:1]; d.main()"
    container = run("docker", "run", "-d", "--network", network, "--name", "demo-streams",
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
        rid = schedule_recording()
        mark = api("/api/bookmarks", dict(item_type="recording", item_id=rid, note="keep"))
        require(mark["item_id"] == rid, "Bookmark references the wrong recording")
        return mark
    finally:
        run("docker", "rm", "-f", container)


def check_playback(url):
    import av

    print("Checking Web MP4 preparation and HTTP Range")
    with urlopen(Request(url, headers={"Range": "bytes=4096-5119"}), timeout=90) as response:
        require(
            response.status == 206
            and response.headers.get_content_type() == "video/mp4"
            and response.headers.get("Content-Range", "").startswith("bytes 4096-5119/")
            and len(response.read(1025)) == 1024,
            "MP4 Range seek failed",
        )

    print("Web MP4 Range passed. Checking runner PyAV HTTP seek and decode at 5s")
    with av.logging.Capture(local=False), av.open(url, timeout=(15, 30)) as media:
        video = media.streams.video[0]
        origin = video.start_time or 0
        target = origin + int(5 / video.time_base)
        media.seek(target, stream=video, backward=True)
        for frame in media.decode(video):
            if frame.pts is not None and frame.pts >= target:
                require((frame.pts - target) * video.time_base < 1 and frame.width and frame.height,
                        "Decoded frame outside the 5s seek window")
                print("Runner decoded a video frame at 5s")
                return
    raise SystemExit("No decoded video frame at 5s")


def diagnose_web_ffmpeg(path):
    """Compare the old bundled HTTP client with numeric loopback, outside the acceptance gate."""
    web = (*COMPOSE, "exec", "-T", "web", "python", "-c")
    try:
        binary = run(*web, "import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())", timeout=20)
    except SystemExit as exc:
        print("Diagnostic Web FFmpeg lookup:", exc)
        return
    print("Diagnostic Web FFmpeg lookup passed")
    wrapper = (
        "import os, resource, sys; from iptv_pilot.common.ffmpeg import ffmpeg_environment; "
        "resource.setrlimit(resource.RLIMIT_CORE, (0, 0)); "
        "os.execve(sys.argv[1], sys.argv[1:], ffmpeg_environment(sys.argv[1]))"
    )
    for host in ("127.0.0.1", "localhost"):
        label = "Diagnostic Web FFmpeg HTTP " + host
        try:
            frame = run(*web, wrapper, binary, "-nostdin", "-v", "error", "-rw_timeout", "10000000",
                        "-ss", "5", "-i", f"http://{host}:8080{path}", "-frames:v", "1",
                        "-f", "image2pipe", "-vcodec", "mjpeg", "-", timeout=30)
            print(label, "decoded" if frame.startswith(b"\xff\xd8") else "no JPEG")
        except SystemExit as exc:
            print(label, exc)


def playback(mark, *, diagnose=False):
    print("Checking bookmark and playback seek")
    rid = mark["item_id"]
    require(re.fullmatch("[0-9a-f]{24}", rid), "Invalid recording ID")
    require(mark["item_type"] == "recording" and mark["note"] == "keep"
            and mark in api("/api/bookmarks"), "Bookmark changed")
    row = api("/api/recordings/" + rid)["recording"]
    require(row["status"] == "completed" and row["media_state"] == "available", "Recording unavailable")
    require(row["capture_state"] == "completed" and row["partial"] is False
            and not row.get("recording_parts"), "Partial recording")
    require(row["duration_sec"] >= 60 and row["size_bytes"] >= 1048576, "Short or empty capture")
    require(any(s["_id"] == row["subscription_id"] and s["enabled"] for s in api("/api/subscriptions")),
            "Missing schedule")
    require(any(c["channel_id"] == "test" for c in api("/api/channels")), "Missing channel")
    method = row.get("capture_method")
    if method in ("ffmpeg", "pyav"):
        print("Recorder capture method:", method)
    path = f"/api/recordings/{rid}/play"
    check_playback(BASE + path)
    if diagnose:
        diagnose_web_ffmpeg(path)


def check_backup_access():
    directory = Path("data/portable/backup").stat()
    require(directory.st_uid == os.getuid() != 0 and directory.st_mode & 0o777 == 0o700,
            "Expected private launcher-owned backup directory")
    probe = """
test -w /data/backup && test -x /data/backup && echo writable
test -r /scripts/backup.sh && echo readable
mongodump --version >/dev/null && echo mongodump
exit 0
"""
    for label, options in (("default", ()), ("host", ("--user", f"{os.getuid()}:{os.getgid()}"))):
        checks = run(*COMPOSE, "--profile", "maintenance", "run", "--rm", "--no-deps", "-T",
                     *options, "--entrypoint", "sh", "backup", "-c", probe).splitlines()
        print(label, "backup writable", b"writable" in checks, "mongodump available", b"mongodump" in checks)
        if options:
            require({b"writable", b"readable", b"mongodump"}.issubset(checks), "Backup prerequisites failed")


def verify_backup(recording_id):
    history = Path(".portable-history")
    snapshot = (history / "latest").read_text().strip()
    require(re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9._-]*", snapshot), "Invalid snapshot ID")
    meta = dict(line.split("=", 1) for line in (history / snapshot / "backup.meta").read_text().splitlines())
    name = meta["BACKUP_ARCHIVE"]
    require(meta["BACKUP_STATUS"] == "attached" and re.fullmatch(r"iptv_\d{8}_\d{6}\.archive\.gz", name),
            "Backup not attached")
    path = Path("data/portable/backup") / name
    require(not path.is_symlink() and path.is_file() and path.stat().st_size > 0, "Missing archive")
    with path.open("rb") as archive:
        require(hashlib.file_digest(archive, "sha256").hexdigest() == meta["BACKUP_SHA256"],
                "Backup digest mismatch")
    with gzip.open(path) as archive:
        data = archive.read()
    require(recording_id.encode() in data or bytes.fromhex(recording_id) in data,
            "Synthetic recording missing from backup")
    print("Snapshot archive, SHA-256 and recording ID verified")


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
    config = json.loads(run(*COMPOSE, "config", "--format", "json"))
    services = config["services"]
    network = config["networks"]["iptv"]["name"]
    require(network == PROJECT + "_iptv", "Unexpected Compose network")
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
    mark = record(network)
    playback(mark, diagnose=True)
    if version == OLD:
        check_backup_access()
        launch("upgrade", TARGET)
        verify_backup(mark["item_id"])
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
    pr = env.get("GITHUB_EVENT_NAME") == "pull_request" and env.get("GITHUB_BASE_REF") == "main"
    require(
        env.get("HOST_TYPE") == "github-hosted"
        and env.get("GITHUB_REPOSITORY") == REPO
        and (pr or (env.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
                     and env.get("GITHUB_REF") == "refs/heads/main"))
        and platform.system() == "Linux"
        and platform.machine() == "x86_64",
        "Requires disposable hosted Linux x86-64 runner on main or a PR targeting main",
    )
    os.umask(0o077)
    require(not env.get("DOCKER_HOST") and not env.get("DOCKER_CONTEXT"), "Local Docker only")
    root = Path(tempfile.mkdtemp(dir=env["RUNNER_TEMP"]))
    if pr:
        revision = "d2ecc1324ef165b3144b2e03fe0310f725e1cb17"  # Published rc.6 image
        archive = build_bundle(version=TARGET, output_dir=root)["tar_gz"]
    else:
        revision = env["RELEASE_SHA"]
        print("Verifying release assets against tagged sources")
        archive = release_bundle(root, env["RELEASE_TAG"], revision)
    require(
        not run("docker", "ps", "-aq") and not run("docker", "volume", "ls", "-q"),
        "Expected an empty Docker host",
    )
    print("Installing isolated runner playback client")
    client = root / "client"
    run("python3", "-m", "pip", "--isolated", "install", "--disable-pip-version-check",
        "--index-url", "https://pypi.org/simple", "--only-binary=:all:", "--no-deps",
        "--target", client, "av==18.1.1", timeout=120)
    sys.path.insert(0, str(client))
    for version, sha in [(TARGET, revision), (OLD, OLD_SHA)]:
        print("Verifying image", version)
        image = IMAGE + ":" + version
        run("docker", "pull", "--platform", "linux/amd64", image)
        info = json.loads(run("docker", "image", "inspect", image))[0]
        require((info["Os"], info["Architecture"]) == ("linux", "amd64"), "Wrong image platform")
        if version == OLD:
            require(OLD_DIGESTS.intersection(info["RepoDigests"]), "Baseline image digest changed")
        labels = info["Config"]["Labels"]
        require(
            labels["org.opencontainers.image.version"] == version
            and labels["org.opencontainers.image.revision"] == sha
            and labels["org.opencontainers.image.source"] == "https://github.com/" + REPO,
            f"Unexpected image provenance for {version}",
        )
    for version in ((OLD,) if pr else (TARGET, OLD)):
        print("Testing", version)
        try:
            scenario(archive, version)
        except (Exception, SystemExit):
            # Fixed service and state names only. Never dump logs, env, or inspect output.
            for state in ("running", "exited", "restarting"):
                result = subprocess.run((*COMPOSE, "ps", "--all", "--services", "--status", state),
                                        capture_output=True, timeout=10)
                known = {"web", "recorder", "encoder", "background", "mongodb", "mongo-init"}
                print(state, sorted(known.intersection(result.stdout.decode().split())))
            raise
    print("Portable Linux acceptance passed")


if __name__ == "__main__":
    try:
        main()
    except HTTPError as exc:
        raise SystemExit(f"HTTP {exc.code} during acceptance") from None
    except Exception as exc:
        raise SystemExit(f"Acceptance failed: {type(exc).__name__}") from None
