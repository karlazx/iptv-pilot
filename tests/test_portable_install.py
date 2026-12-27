"""Tests for versioned portable install bundles, launcher logic, and multi-arch config."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tarfile
import zipfile
from pathlib import Path

import pytest

from scripts import package_portable

ROOT = Path(__file__).resolve().parents[1]


def _bash_exe() -> str:
    if os.name == "nt":
        git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
        if git_bash.is_file():
            return str(git_bash)
    found = shutil.which("bash")
    if not found:
        pytest.skip("bash is required")
    return found


def _stub_tools(bin_dir: Path, log_file: Path) -> None:
    bin_dir.mkdir(parents=True, exist_ok=True)
    docker_stub = bin_dir / "docker"
    docker_stub.write_text(
        f"""#!/bin/bash
echo "DOCKER:$*" >> "{log_file.as_posix()}"
if [ "$1" = "--version" ]; then echo "Docker version 27.5.1"; exit 0; fi
if [ "$1" = "info" ]; then
  if [ "$2" = "--format" ]; then echo "${{STUB_DOCKER_PLAT:-linux/arm64}}"; else echo "ok"; fi
  exit 0
fi
if [ "$1" = "compose" ]; then
  shift
  if [ "$1" = "version" ]; then
    echo "${{STUB_COMPOSE_VERSION:-2.31.0}}"
    exit 0
  fi
  # Skip global compose options to find subcommand
  while [ "$#" -gt 0 ]; do
    case "$1" in
      -p|--env-file|-f|--profile) shift 2 ;;
      *) break ;;
    esac
  done
  cmd="$1"
  case "$cmd" in
    config)
      if [ "$2" = "--services" ]; then printf 'mongodb\\nmongo-init\\nweb\\nrecorder\\nencoder\\nbackground\\n'; fi
      exit 0
      ;;
    port)
      echo "${{STUB_OWNED_PORT:-}}"
      exit 0
      ;;
    ps)
      echo "NAME STATUS"
      echo "iptv-pilot-portable-web-1 Up (healthy)"
      exit 0
      ;;
    logs)
      echo "web | connected mongodb://iptv_user:supersecret@mongodb:27017/iptv_pilot"
      echo "web | fetched https://user:pass@stream.example.invalid/live.m3u8?token=tok123&sig=sig456"
      exit 0
      ;;
    run)
      if echo "$*" | grep -q "backup"; then
        mkdir -p "${{IPTV_DATA_DIR:-./data/portable}}/backup"
        echo "fake" > "${{IPTV_DATA_DIR:-./data/portable}}/backup/iptv_20260101_000000.archive.gz"
      fi
      exit 0
      ;;
    pull|up|stop)
      exit 0
      ;;
  esac
fi
exit 0
""",
        encoding="utf-8",
    )
    curl_stub = bin_dir / "curl"
    curl_stub.write_text(
        """#!/bin/bash
if [ "${STUB_HEALTH_FAIL:-0}" = "1" ]; then exit 22; fi
echo '{"status":"ok"}'
exit 0
""",
        encoding="utf-8",
    )
    for exe in (docker_stub, curl_stub):
        exe.write_bytes(exe.read_bytes().replace(b"\r\n", b"\n"))
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR)


def _unpack_bundle(tmp_path: Path, version: str = "0.1.0") -> Path:
    out_dir = tmp_path / "dist"
    artifacts = package_portable.build_bundle(version=version, output_dir=out_dir)
    extract_dir = tmp_path / "unpacked"
    with tarfile.open(artifacts["tar_gz"], "r:gz") as tf:
        tf.extractall(extract_dir, filter="data")
    return extract_dir / f"iptv-pilot-portable-{version}"


def test_shell_scripts_use_lf_and_pass_bash_syntax_check():
    bash = _bash_exe()
    for rel in ("iptv-pilot.sh", "mac.command", "scripts/db/backup.sh"):
        script = ROOT / rel
        raw = script.read_bytes()
        assert b"\r\n" not in raw, f"CRLF line ending found in {rel}"
        proc = subprocess.run([bash, "-n", str(script)], capture_output=True, text=True)
        assert proc.returncode == 0, f"bash -n failed for {rel}: {proc.stderr}"


def test_multiarch_dockerfile_and_release_workflow_separate_intel_variants():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert 'arch="$(dpkg --print-architecture)"' in dockerfile
    assert 'if [ "$INSTALL_FFMPEG" = "1" ] && [ "$arch" = arm64 ]; then need_sys_ffmpeg="1"; fi' in dockerfile
    assert 'if [ "$INSTALL_SYSTEM_FFMPEG" = "1" ] && [ "$arch" = amd64 ]; then set -- "$@" intel-media-va-driver; fi' in dockerfile

    release = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "docker/setup-qemu-action@v3" in release
    assert release.count("platforms: linux/amd64,linux/arm64") == 2
    assert release.count("platforms: linux/amd64\n") == 2
    assert "scripts.package_portable" in release
    assert "dist/portable/*" in release

    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "docker-compose.portable.yml" in ci
    assert "docker-compose.portable-demo.yml" in ci
    assert "scripts.package_portable" in ci


def test_portable_compose_overlays_enforce_loopback_and_isolation():
    portable = (ROOT / "docker-compose.portable.yml").read_text(encoding="utf-8")
    assert '"127.0.0.1:${WEB_PORT:-5190}:8080"' in portable
    assert "portable-db:/data/db" in portable
    assert "/nas/" not in portable
    assert "devices:" not in portable
    assert "pull_policy: missing" in portable
    assert "env_file: !reset []" in portable
    assert "RECORDING_CONCURRENCY: ${RECORDING_CONCURRENCY:-1}" in portable
    assert "RECORDING_ENCODE_ENABLED: ${RECORDING_ENCODE_ENABLED:-false}" in portable
    assert "ASR_BACKEND: ${ASR_BACKEND:-mock}" in portable
    assert "WATCH_ENABLED: ${WATCH_ENABLED:-0}" in portable

    demo = (ROOT / "docker-compose.portable-demo.yml").read_text(encoding="utf-8")
    assert '"127.0.0.1:${WEB_PORT:-5191}:8080"' in demo
    assert "volumes: !reset []" in demo
    assert "pull_policy: missing" in demo


def test_package_portable_builds_verifies_and_detects_tampering(tmp_path: Path):
    out_dir = tmp_path / "out"
    artifacts = package_portable.build_bundle(version="v0.1.0", output_dir=out_dir)
    assert artifacts["tar_gz"].is_file()
    assert artifacts["zip"].is_file()
    assert artifacts["checksums"].is_file()

    manifest = package_portable.verify_bundle(artifacts["tar_gz"])
    assert manifest["version"] == "0.1.0"
    assert manifest["platforms"] == ["linux/amd64", "linux/arm64"]
    assert manifest["intel_only_variants"] == ["live-normalizer", "asr-intel"]
    assert package_portable.verify_bundle(artifacts["zip"])["version"] == "0.1.0"

    # Check executable bit preserved in tar.gz and zip
    with tarfile.open(artifacts["tar_gz"], "r:gz") as tf:
        members = {m.name: m.mode for m in tf.getmembers()}
        assert members["iptv-pilot-portable-0.1.0/iptv-pilot.sh"] & 0o111
        assert members["iptv-pilot-portable-0.1.0/mac.command"] & 0o111
        assert members["iptv-pilot-portable-0.1.0/scripts/db/backup.sh"] & 0o111
    with zipfile.ZipFile(artifacts["zip"], "r") as zf:
        zinfo = zf.getinfo("iptv-pilot-portable-0.1.0/iptv-pilot.sh")
        assert ((zinfo.external_attr >> 16) & 0o111) != 0

    # Tamper detection
    unpacked = tmp_path / "tamper"
    with tarfile.open(artifacts["tar_gz"], "r:gz") as tf:
        tf.extractall(unpacked, filter="data")
    bundle_dir = unpacked / "iptv-pilot-portable-0.1.0"
    (bundle_dir / "iptv-pilot.sh").write_text("tampered\n", encoding="utf-8")
    with pytest.raises(ValueError, match="checksum mismatch"):
        package_portable.verify_bundle(bundle_dir)


def test_portable_launcher_preflight_lifecycle_redaction_and_rollback(tmp_path: Path):
    bash = _bash_exe()
    bundle = _unpack_bundle(tmp_path, "0.1.0")
    bin_dir = tmp_path / "bin"
    log_file = tmp_path / "docker.log"
    _stub_tools(bin_dir, log_file)

    cpu_avx = tmp_path / "cpuinfo_avx"
    cpu_avx.write_text("processor\t: 0\nflags\t\t: fpu sse4_2 avx avx2\n", encoding="utf-8")
    cpu_no_avx = tmp_path / "cpuinfo_no_avx"
    cpu_no_avx.write_text("processor\t: 0\nflags\t\t: fpu sse4_2\n", encoding="utf-8")

    data_dir = tmp_path / "portable-data"
    base_env = {
        **os.environ,
        "PATH": f"{bin_dir.as_posix()}{os.pathsep}{os.environ.get('PATH', '')}",
        "IPTV_DATA_DIR": data_dir.as_posix(),
        "IPTV_PORTABLE_OS": "linux",
        "IPTV_PORTABLE_ARCH": "x86_64",
        "IPTV_PORTABLE_CPUINFO_FILE": cpu_avx.as_posix(),
        "IPTV_PORTABLE_CPU_CORES": "4",
        "IPTV_PORTABLE_MEM_MIB": "8192",
        "IPTV_PORTABLE_DISK_FREE_GIB": "50",
        "IPTV_PORTABLE_PORT_IN_USE": "0",
    }

    def run_sh(args: list[str], extra_env: dict[str, str] | None = None, check: bool = True):
        # Prepend stub bin inside bash so MSYS2/Git Bash does not shadow stub curl with /mingw64/bin/curl.
        return subprocess.run(
            [
                bash,
                "-c",
                'bin="$1"; shift; command -v cygpath >/dev/null 2>&1 && bin="$(cygpath -u "$bin")"; export PATH="$bin:$PATH"; exec "$BASH" ./iptv-pilot.sh "$@"',
                "run_sh",
                bin_dir.as_posix(),
                *args,
            ],
            cwd=bundle,
            env={**base_env, **(extra_env or {})},
            capture_output=True,
            text=True,
            check=check,
        )

    # 1. Preflight pass & failure cases
    assert "Preflight passed" in run_sh(["preflight"]).stdout
    no_avx = run_sh(["preflight"], {"IPTV_PORTABLE_CPUINFO_FILE": cpu_no_avx.as_posix()}, check=False)
    assert no_avx.returncode != 0 and "AVX" in no_avx.stderr
    old_compose = run_sh(["preflight"], {"STUB_COMPOSE_VERSION": "2.20.0"}, check=False)
    assert old_compose.returncode != 0 and "2.24.4" in old_compose.stderr
    low_disk = run_sh(["preflight"], {"IPTV_PORTABLE_DISK_FREE_GIB": "4"}, check=False)
    assert low_disk.returncode != 0 and "disk" in low_disk.stderr.lower()
    low_spec_lite = run_sh(["preflight"], {"IPTV_PORTABLE_CPU_CORES": "2", "IPTV_PORTABLE_MEM_MIB": "4096"})
    assert "EXPERIMENTAL" in low_spec_lite.stdout
    low_spec_smart = run_sh(["--mode", "smart", "preflight"], {"IPTV_PORTABLE_CPU_CORES": "2", "IPTV_PORTABLE_MEM_MIB": "4096"}, check=False)
    assert low_spec_smart.returncode != 0 and "--allow-low-spec" in low_spec_smart.stderr

    # 2. Lite config & start (no model fetch, random 48-hex password not printed)
    cfg = run_sh(["config"])
    env_file = bundle / ".env.portable.local"
    env_text = env_file.read_text(encoding="utf-8")
    assert "COMPOSE_PROFILES=compact\n" in env_text
    assert "RECORDING_CONCURRENCY=1\n" in env_text
    assert "RECORDING_ENCODE_ENABLED=false\n" in env_text
    assert "ASR_BACKEND=mock\n" in env_text
    assert "WATCH_ENABLED=0\n" in env_text
    pw = next(line.split("=", 1)[1] for line in env_text.splitlines() if line.startswith("IPTV_DB_PASSWORD="))
    assert len(pw) == 48 and pw not in cfg.stdout

    started = run_sh(["start"])
    assert "http://127.0.0.1:5190/" in started.stdout
    assert "fetch_sensevoice_models" not in log_file.read_text(encoding="utf-8")

    # 3. Demo isolated environment
    demo_start = run_sh(["demo", "start"])
    assert "http://127.0.0.1:5191/" in demo_start.stdout
    assert (bundle / ".env.portable-demo.local").is_file()
    run_sh(["demo", "stop"])

    # 4. Opt-in enable-smart fetches SenseVoice models
    run_sh(["enable-smart"])
    assert "COMPOSE_PROFILES=compact,ai\n" in env_file.read_text(encoding="utf-8")
    assert "ASR_BACKEND=sherpa_sensevoice\n" in env_file.read_text(encoding="utf-8")
    assert "fetch_sensevoice_models" in log_file.read_text(encoding="utf-8")

    # 5. Redacted diagnostics scrubs every secret
    with env_file.open("a", encoding="utf-8") as fh:
        fh.write("LLM_API_KEY=sk-test-secret-123\nSMTP_PASSWORD=mail-secret-456\n")
    diag = run_sh(["diagnose"])
    diag_files = list((data_dir / "diagnostics").glob("diag-*.txt"))
    assert len(diag_files) == 1
    diag_text = diag_files[0].read_text(encoding="utf-8")
    assert "Redacted diagnostic report saved" in diag.stdout
    for secret in (pw, "sk-test-secret-123", "mail-secret-456", "supersecret", "user:pass", "tok123", "sig456"):
        assert secret not in diag_text, f"Secret leaked in diagnostic report: {secret}"
    assert "[REDACTED]" in diag_text
    assert "?token=[REDACTED]&sig=[REDACTED]" in diag_text
    assert "\\1[REDACTED]" not in diag_text

    # 6. Backup, upgrade, and rollback
    run_sh(["backup"])
    run_sh(["upgrade", "0.2.0"])
    assert "APP_TAG=0.2.0\n" in env_file.read_text(encoding="utf-8")
    assert "IPTV_PILOT_AI_TAG=0.2.0-ai\n" in env_file.read_text(encoding="utf-8")
    rb = run_sh(["rollback"])
    assert "APP_TAG=0.1.0\n" in env_file.read_text(encoding="utf-8")
    assert "mongorestore" in rb.stdout

    # 7. Data-preserving stop never runs down -v
    run_sh(["stop"])
    logs = log_file.read_text(encoding="utf-8")
    assert "down -v" not in logs

    # 8. mac.command delegates to iptv-pilot.sh inside unpacked portable bundle
    mac_res = subprocess.run(
        [
            bash,
            "-c",
            'bin="$1"; shift; command -v cygpath >/dev/null 2>&1 && bin="$(cygpath -u "$bin")"; export PATH="$bin:$PATH"; exec "$BASH" ./mac.command "$@"',
            "run_mac",
            bin_dir.as_posix(),
            "status",
        ],
        cwd=bundle,
        env=base_env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "Mode:" in mac_res.stdout and "APP_TAG" not in mac_res.stdout


def test_portable_docs_list_batch2_experimental_and_pending_verification():
    zh = (ROOT / "docs" / "portable-install.md").read_text(encoding="utf-8")
    en = (ROOT / "docs" / "portable-install.en.md").read_text(encoding="utf-8")
    for text in (zh, en):
        assert "linux/amd64" in text
        assert "linux/arm64" in text
        assert "live-normalizer" in text
        assert "asr-intel" in text
        assert "2" in text and "4 GiB" in text
    assert "第二批" in zh and "待验" in zh and "仅试验档" in zh
    assert "Batch 2" in en and "Pending real host" in en and "Experimental only" in en
