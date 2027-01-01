"""Tests for versioned portable install bundles, launcher safety, diagnostics, and multi-arch config."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tarfile
import zipfile
from pathlib import Path

import pytest
import yaml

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
if [ "${{STUB_CHECK_ENV:-}}" = 1 ]; then
  [ -z "${{RECORDINGS_PATH+x}}${{MONGODB_SERVER_TAG+x}}${{WATCH_MEDIA_PATH+x}}${{APP_TAG+x}}" ] || exit 81
  [ "$DOCKER_CONTEXT" = synthetic ] && [ -n "$IPTV_DATA_DIR" ] || exit 82
fi
if [ "$1" = "--version" ]; then echo "Docker version 27.5.1"; exit 0; fi
if [ "$1" = "info" ]; then
  if [ "$2" = "--format" ]; then echo "${{STUB_DOCKER_PLAT:-linux/arm64}}"; else echo "ok"; fi
  exit 0
fi
if [ "$1" = "image" ] && [ "$2" = "inspect" ]; then
  echo "IMAGE_INSPECT_PLATFORM=${{DOCKER_DEFAULT_PLATFORM:-}} REF=${{!#}}" >> "{log_file.as_posix()}"
  if [ "${{STUB_MISSING_IMAGE:-0}}" = "1" ]; then exit 1; fi
  echo "${{STUB_IMAGE_PLATFORM:-linux/amd64}}"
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
  shift
  case "$cmd" in
    config)
      if [ "${{1:-}}" = "--services" ]; then
        printf 'mongodb\\nmongo-init\\nweb\\nrecorder\\nencoder\\nbackground\\n'
      fi
      exit 0
      ;;
    port)
      echo "${{STUB_OWNED_PORT:-}}"
      exit 0
      ;;
    ps)
      quiet=0
      status_filter=""
      target=""
      while [ "$#" -gt 0 ]; do
        case "$1" in
          -q) quiet=1; shift ;;
          -a) shift ;;
          --status) status_filter="$2"; shift 2 ;;
          *) target="$1"; shift ;;
        esac
      done
      if [ "$quiet" = "1" ]; then
        if [ "$status_filter" = "running" ]; then
          case "$target" in
            web) [ "${{STUB_WEB_RUNNING:-web-cid}}" = "none" ] || echo "${{STUB_WEB_RUNNING:-web-cid}}" ;;
            recorder) [ "${{STUB_RECORDER_RUNNING:-rec-cid}}" = "none" ] || echo "${{STUB_RECORDER_RUNNING:-rec-cid}}" ;;
            asr) [ -z "${{STUB_ASR_STILL_RUNNING:-}}" ] || echo "$STUB_ASR_STILL_RUNNING" ;;
            mongodb) [ -z "${{STUB_MONGO_RUNNING:-}}" ] || echo "$STUB_MONGO_RUNNING" ;;
          esac
        else
          case "$target" in
            asr) [ "${{STUB_ASR_EXISTS:-asr-cid}}" = "none" ] || echo "${{STUB_ASR_EXISTS:-asr-cid}}" ;;
          esac
        fi
        exit 0
      fi
      echo "NAME STATUS"
      echo "iptv-pilot-portable-web-1 Up (healthy)"
      exit 0
      ;;
    exec)
      [ "$1 $2" = "-T mongodb" ] || exit 9
      printf '%s' "${{STUB_COUNTS:-}}"
      exit "${{STUB_QUERY_EXIT:-0}}"
      ;;
    stop)
      if [ "${{1:-}}" = "asr" ] && [ "${{STUB_STOP_ASR_FAIL:-0}}" = "1" ]; then
        echo "stub stop asr failed" >&2
        exit 1
      fi
      exit 0
      ;;
    logs)
      echo "web | INFO startup tick healthy"
      echo "web | ERROR failed SMTP_PASSWORD=mail-secret-456 SMTP_HOST=smtp.example.invalid url=https://user:pass@stream.example.invalid/live/ch1.m3u8?token=tok123&sig=sig456 ip=192.168.1.50"
      echo "web | ERROR db connect mongodb://iptv_user:supersecret@mongodb:27017/iptv_pilot"
      exit 0
      ;;
    run)
      if echo "$*" | grep -q "fetch_sensevoice_models"; then
        exit "${{STUB_MODEL_FETCH_EXIT:-0}}"
      fi
      if echo "$*" | grep -q "backup"; then
        [ "${{STUB_BACKUP_FAIL:-}}" != 1 ] || exit 1
        name="${{STUB_BACKUP_NAME:-iptv_20260101_000000.archive.gz}}"
        mkdir -p "${{IPTV_DATA_DIR:-./data/portable}}/backup"
        echo "fake-$name" > "${{IPTV_DATA_DIR:-./data/portable}}/backup/$name"
        echo "backup complete: /data/backup/$name"
      fi
      exit 0
      ;;
    pull)
      exit "${{STUB_PULL_EXIT:-0}}"
      ;;
    up)
      if [ "${{STUB_FAIL_FIRST_UP:-0}}" = 1 ] && [ ! -f .failed-up ]; then
        touch .failed-up
        exit 1
      fi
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
if echo "$*" | grep -q "/api/system/status"; then
  if [ "${STUB_PARTIAL:-0}" = 1 ]; then echo '{"recordings_running":0}'; exit 0; fi
  if [ "${STUB_STATUS_FAIL:-0}" = "1" ]; then exit 22; fi
  printf '{"recordings_running":%s,"recordings_queued":%s,"recordings_imminent":%s}\\n' \
    "${STUB_RECORDINGS_RUNNING:-0}" "${STUB_RECORDINGS_QUEUED:-0}" "${STUB_RECORDINGS_IMMINENT:-0}"
  exit 0
fi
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


def _run_bundle_cmd(
    bash: str,
    bundle: Path,
    bin_dir: Path,
    base_env: dict[str, str],
    script: str,
    args: list[str],
    extra_env: dict[str, str] | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    # Prepend stub bin inside bash so MSYS2/Git Bash does not shadow stub curl with /mingw64/bin/curl.
    return subprocess.run(
        [
            bash,
            "-c",
            f'bin="$1"; shift; command -v cygpath >/dev/null 2>&1 && bin="$(cygpath -u "$bin")"; export PATH="$bin:$PATH"; exec "$BASH" ./{script} "$@"',
            "run_bundle",
            bin_dir.as_posix(),
            *args,
        ],
        cwd=bundle,
        env={**base_env, **(extra_env or {})},
        capture_output=True,
        encoding="utf-8",
        check=check,
    )


def _make_env(
    tmp_path: Path,
    data_dir: Path,
    cpu_avx: Path,
    bin_dir: Path,
    **overrides: str,
) -> dict[str, str]:
    base = {
        **os.environ,
        "PATH": f"{bin_dir.as_posix()}{os.pathsep}{os.environ.get('PATH', '')}",
        "LANG": "en_US.UTF-8",
        "LC_ALL": "en_US.UTF-8",
        "IPTV_DATA_DIR": data_dir.as_posix(),
        "IPTV_PORTABLE_OS": "linux",
        "IPTV_PORTABLE_ARCH": "x86_64",
        "IPTV_PORTABLE_CPUINFO_FILE": cpu_avx.as_posix(),
        "IPTV_PORTABLE_CPU_CORES": "4",
        "IPTV_PORTABLE_MEM_MIB": "8192",
        "IPTV_PORTABLE_DISK_FREE_GIB": "50",
        "IPTV_PORTABLE_PORT_IN_USE": "0",
        "STUB_IMAGE_PLATFORM": "linux/amd64",
    }
    base.update(overrides)
    return base


def _load_compose_yaml(path: Path) -> dict:
    class _ComposeLoader(yaml.SafeLoader):
        pass

    _ComposeLoader.add_constructor("!override", lambda loader, node: loader.construct_sequence(node))
    _ComposeLoader.add_constructor("!reset", lambda loader, node: loader.construct_sequence(node))
    return yaml.load(path.read_text(encoding="utf-8"), Loader=_ComposeLoader)


def _setup_fixture(tmp_path: Path):
    bash = _bash_exe()
    bundle = _unpack_bundle(tmp_path, "0.1.0")
    bin_dir = tmp_path / "bin"
    log_file = tmp_path / "docker.log"
    _stub_tools(bin_dir, log_file)
    cpu_avx = tmp_path / "cpuinfo_avx"
    cpu_avx.write_text("processor\t: 0\nflags\t\t: fpu sse4_2 avx avx2\n", encoding="utf-8")
    data_dir = tmp_path / "portable-data"
    data_dir.mkdir(parents=True)
    env = _make_env(tmp_path, data_dir, cpu_avx, bin_dir)
    return bash, bundle, bin_dir, log_file, data_dir, cpu_avx, env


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
    assert "grep -qx background" in ci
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

    demo_data = _load_compose_yaml(ROOT / "docker-compose.portable-demo.yml")
    demo_text = (ROOT / "docker-compose.portable-demo.yml").read_text(encoding="utf-8")
    assert '"127.0.0.1:${WEB_PORT:-5191}:8080"' in demo_text
    assert "volumes: !reset []" in demo_text
    assert "pull_policy: missing" in demo_text
    bg = demo_data["services"]["background"]
    assert bg["environment"]["RUNTIME_PROFILES"] == "compact"
    assert "scheduler" in bg["environment"]["BACKGROUND_JOBS"]
    assert "demo-seed" in bg["depends_on"]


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

    with tarfile.open(artifacts["tar_gz"], "r:gz") as tf:
        members = {m.name: m.mode for m in tf.getmembers()}
        assert members["iptv-pilot-portable-0.1.0/iptv-pilot.sh"] & 0o111
        assert members["iptv-pilot-portable-0.1.0/mac.command"] & 0o111
        assert members["iptv-pilot-portable-0.1.0/scripts/db/backup.sh"] & 0o111
    with zipfile.ZipFile(artifacts["zip"], "r") as zf:
        zinfo = zf.getinfo("iptv-pilot-portable-0.1.0/iptv-pilot.sh")
        assert ((zinfo.external_attr >> 16) & 0o111) != 0

    unpacked = tmp_path / "tamper"
    with tarfile.open(artifacts["tar_gz"], "r:gz") as tf:
        tf.extractall(unpacked, filter="data")
    bundle_dir = unpacked / "iptv-pilot-portable-0.1.0"
    (bundle_dir / "iptv-pilot.sh").write_text("tampered\n", encoding="utf-8")
    with pytest.raises(ValueError, match="checksum mismatch"):
        package_portable.verify_bundle(bundle_dir)


def test_preflight_large_cpuinfo_avx_no_sigpipe_and_bilingual_output(tmp_path: Path):
    bash, bundle, bin_dir, _log, _data, _cpu, env = _setup_fixture(tmp_path)

    # 12,000-line synthetic cpuinfo with AVX on every line (previously triggered SIGPIPE with tr | grep -q)
    big_avx = tmp_path / "cpuinfo_big_avx"
    big_avx.write_text(("flags\t\t: fpu sse sse2 avx avx2\r\n") * 12000, encoding="utf-8")
    ok = _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["preflight"], {"IPTV_PORTABLE_CPUINFO_FILE": big_avx.as_posix()})
    assert "Preflight passed" in ok.stdout

    big_no_avx = tmp_path / "cpuinfo_big_no_avx"
    big_no_avx.write_text(("flags\t\t: fpu sse sse2\r\n") * 12000, encoding="utf-8")
    bad = _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["preflight"], {"IPTV_PORTABLE_CPUINFO_FILE": big_no_avx.as_posix()}, check=False)
    assert bad.returncode != 0 and "AVX" in bad.stderr

    # System locale auto-selection and explicit --lang override
    zh_auto = _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["preflight"], {"LANG": "zh_CN.UTF-8", "LC_ALL": "zh_CN.UTF-8"})
    assert "预检通过" in zh_auto.stdout
    en_override = _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["--lang", "en", "preflight"], {"LANG": "zh_CN.UTF-8", "LC_ALL": "zh_CN.UTF-8"})
    assert "Preflight passed" in en_override.stdout
    zh_override = _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["preflight", "--lang", "zh"], {"LANG": "en_US.UTF-8", "LC_ALL": "en_US.UTF-8"})
    assert "预检通过" in zh_override.stdout

    # Low-spec, Compose version, and disk checks
    old_compose = _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["preflight"], {"STUB_COMPOSE_VERSION": "2.20.0"}, check=False)
    assert old_compose.returncode != 0 and "2.24.4" in old_compose.stderr
    low_disk = _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["preflight"], {"IPTV_PORTABLE_DISK_FREE_GIB": "4"}, check=False)
    assert low_disk.returncode != 0 and "disk" in low_disk.stderr.lower()
    low_spec_lite = _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["preflight"], {"IPTV_PORTABLE_CPU_CORES": "2", "IPTV_PORTABLE_MEM_MIB": "4096"})
    assert "EXPERIMENTAL" in low_spec_lite.stdout
    low_spec_smart = _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["--mode", "smart", "preflight"], {"IPTV_PORTABLE_CPU_CORES": "2", "IPTV_PORTABLE_MEM_MIB": "4096"}, check=False)
    assert low_spec_smart.returncode != 0 and "--allow-low-spec" in low_spec_smart.stderr


def test_storage_mount_loss_guard_never_mkdirs_missing_custom_dir(tmp_path: Path):
    bash, bundle, bin_dir, _log, data_dir, cpu_avx, _env = _setup_fixture(tmp_path)
    missing_mount = tmp_path / "missing-external-disk"
    missing_env = _make_env(tmp_path, missing_mount, cpu_avx, bin_dir)

    pf = _run_bundle_cmd(bash, bundle, bin_dir, missing_env, "iptv-pilot.sh", ["preflight"], check=False)
    assert pf.returncode != 0 and not missing_mount.exists()
    st = _run_bundle_cmd(bash, bundle, bin_dir, missing_env, "iptv-pilot.sh", ["start"], check=False)
    assert st.returncode != 0 and not missing_mount.exists()

    # Diagnose falls back to bundle/diagnostics without creating the missing disk path.
    diag = _run_bundle_cmd(bash, bundle, bin_dir, missing_env, "iptv-pilot.sh", ["diagnose", "--lang", "zh"])
    assert not missing_mount.exists()
    assert list((bundle / "diagnostics").glob("diag-*.txt"))
    assert "常见故障与排查建议" in next((bundle / "diagnostics").glob("diag-*.txt")).read_text(encoding="utf-8")
    assert "白名单脱敏诊断报告已保存" in diag.stdout

    # Initialize real temp data dir, then remove .iptv-storage-marker to simulate detached disk.
    ok_env = _make_env(tmp_path, data_dir, cpu_avx, bin_dir)
    _run_bundle_cmd(bash, bundle, bin_dir, ok_env, "iptv-pilot.sh", ["start"])
    marker = data_dir / ".iptv-storage-marker"
    assert marker.is_file()
    marker.unlink()
    detached_pf = _run_bundle_cmd(bash, bundle, bin_dir, ok_env, "iptv-pilot.sh", ["preflight"], check=False)
    assert detached_pf.returncode != 0 and "marker" in detached_pf.stderr.lower()
    detached_st = _run_bundle_cmd(bash, bundle, bin_dir, ok_env, "iptv-pilot.sh", ["start"], check=False)
    assert detached_st.returncode != 0 and not marker.exists()


def test_transactional_enable_smart_upgrade_and_strict_asr_stop(tmp_path: Path):
    bash, bundle, bin_dir, log_file, _data, _cpu, env = _setup_fixture(tmp_path)
    env_file = bundle / ".env.portable.local"

    # Lite config & start write compact profile and never fetch models.
    cfg = _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["config"])
    pw = next(line.split("=", 1)[1] for line in env_file.read_text(encoding="utf-8").splitlines() if line.startswith("IPTV_DB_PASSWORD="))
    assert len(pw) == 48 and pw not in cfg.stdout
    started = _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["start"])
    assert "http://127.0.0.1:5190/" in started.stdout
    assert "fetch_sensevoice_models" not in log_file.read_text(encoding="utf-8")

    # Demo writes COMPOSE_PROFILES=compact for background scheduler.
    demo_start = _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["demo", "start"])
    assert "http://127.0.0.1:5191/" in demo_start.stdout
    assert "COMPOSE_PROFILES=compact\n" in (bundle / ".env.portable-demo.local").read_text(encoding="utf-8")
    _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["demo", "stop"])

    # Pull exit 78 during enable-smart must leave live env in lite with no staging leftover.
    fail_pull = _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["enable-smart"], {"STUB_PULL_EXIT": "78"}, check=False)
    assert fail_pull.returncode != 0
    assert "COMPOSE_PROFILES=compact\n" in env_file.read_text(encoding="utf-8")
    assert "ASR_BACKEND=mock\n" in env_file.read_text(encoding="utf-8")
    assert "WATCH_ENABLED=0\n" in env_file.read_text(encoding="utf-8")
    assert not list(bundle.glob(".env.portable.local.staging.*"))

    # Model fetch failure must also leave live env in lite.
    fail_model = _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["enable-smart"], {"STUB_MODEL_FETCH_EXIT": "1"}, check=False)
    assert fail_model.returncode != 0
    assert "COMPOSE_PROFILES=compact\n" in env_file.read_text(encoding="utf-8")

    # Successful enable-smart switches config and reconciles status/mode automatically.
    _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["enable-smart"])
    assert "COMPOSE_PROFILES=compact,ai\n" in env_file.read_text(encoding="utf-8")
    assert "ASR_BACKEND=sherpa_sensevoice\n" in env_file.read_text(encoding="utf-8")
    status_out = _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["status"]).stdout
    assert "Mode: smart" in status_out
    mismatch = _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["--mode", "lite", "start"], check=False)
    assert mismatch.returncode != 0 and "disable-smart" in mismatch.stderr

    # Strict asr stop: failure is never swallowed on disable-smart.
    stop_fail = _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["disable-smart"], {"STUB_STOP_ASR_FAIL": "1"}, check=False)
    assert stop_fail.returncode != 0
    assert "COMPOSE_PROFILES=compact,ai\n" in env_file.read_text(encoding="utf-8")
    _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["disable-smart"])
    assert "COMPOSE_PROFILES=compact\n" in env_file.read_text(encoding="utf-8")
    assert "--profile ai stop asr" in log_file.read_text(encoding="utf-8")

    # mac.command delegates cleanly inside unpacked bundle.
    mac_res = _run_bundle_cmd(bash, bundle, bin_dir, env, "mac.command", ["status"])
    assert "Mode: lite" in mac_res.stdout and "APP_TAG" not in mac_res.stdout


def test_linux_upgrade_backup_identity_and_failure(tmp_path: Path):
    bash, bundle, tools, log, _, _, env = _setup_fixture(tmp_path)
    _run_bundle_cmd(bash, bundle, tools, env, "iptv-pilot.sh", ["start"])
    config = bundle / ".env.portable.local"
    before = config.read_bytes()
    result = _run_bundle_cmd(bash, bundle, tools, env, "iptv-pilot.sh", ["upgrade", "0.2.0"],
                             {"STUB_BACKUP_FAIL": "1"}, check=False)
    assert result.returncode != 0 and config.read_bytes() == before
    identity = subprocess.check_output([bash, "-c", 'echo "$EUID:$(id -g)"'], text=True).strip()
    user = "" if identity.startswith("0:") else f" --user {identity}"
    assert f"--profile maintenance run --rm{user} backup" in log.read_text(encoding="utf-8")


def test_upgrade_rollback_guards_bound_archives_and_arm64_enforcement(tmp_path: Path):
    bash, bundle, bin_dir, log_file, _data, _cpu, env = _setup_fixture(tmp_path)
    env_file = bundle / ".env.portable.local"
    _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["start"])

    # In-flight and imminent recordings block upgrade.
    rec_busy = _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["upgrade", "0.2.0"], {"STUB_RECORDINGS_RUNNING": "1"}, check=False)
    assert rec_busy.returncode != 0 and "APP_TAG=0.1.0\n" in env_file.read_text(encoding="utf-8")
    rec_soon = _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["upgrade", "0.2.0"], {"STUB_RECORDINGS_IMMINENT": "1"}, check=False)
    assert rec_soon.returncode != 0 and "APP_TAG=0.1.0\n" in env_file.read_text(encoding="utf-8")

    # Failed pull during upgrade preserves APP_TAG=0.1.0.
    up_pull_fail = _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["upgrade", "0.2.0"], {"STUB_PULL_EXIT": "78"}, check=False)
    assert up_pull_fail.returncode != 0 and "APP_TAG=0.1.0\n" in env_file.read_text(encoding="utf-8")

    # Failed health check during upgrade restores APP_TAG=0.1.0.
    up_health_fail = _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["upgrade", "0.2.0"], {"STUB_HEALTH_FAIL": "1"}, check=False)
    assert up_health_fail.returncode != 0 and "APP_TAG=0.1.0\n" in env_file.read_text(encoding="utf-8")

    # Successful upgrade binds archive_A; later standalone backup creates archive_B.
    _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["upgrade", "0.2.0"], {"STUB_BACKUP_NAME": "iptv_archive_A.archive.gz"})
    assert "APP_TAG=0.2.0\n" in env_file.read_text(encoding="utf-8")
    pre020_snap = sorted(p.name for p in (bundle / ".portable-history").iterdir() if p.is_dir() and p.name.endswith("-pre-0.2.0"))[-1]
    _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["backup"], {"STUB_BACKUP_NAME": "iptv_archive_B.archive.gz"})

    # In-flight recording blocks rollback too.
    rb_busy = _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["rollback", pre020_snap], {"STUB_RECORDINGS_RUNNING": "1"}, check=False)
    assert rb_busy.returncode != 0 and "APP_TAG=0.2.0\n" in env_file.read_text(encoding="utf-8")

    # Downgrade without --confirm-downgrade is blocked.
    rb_no_confirm = _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["rollback", pre020_snap], check=False)
    assert rb_no_confirm.returncode != 0 and "--confirm-downgrade" in rb_no_confirm.stderr
    assert "APP_TAG=0.2.0\n" in env_file.read_text(encoding="utf-8")

    # MongoDB tag mismatch is blocked even with --confirm-downgrade until --confirm-db-downgrade.
    env_file.write_text(env_file.read_text(encoding="utf-8").replace("MONGODB_SERVER_TAG=8.2.0-ubi9", "MONGODB_SERVER_TAG=8.3.0-ubi9"), encoding="utf-8", newline="\n")
    rb_db_block = _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["rollback", pre020_snap, "--confirm-downgrade"], check=False)
    assert rb_db_block.returncode != 0 and "--confirm-db-downgrade" in rb_db_block.stderr

    # Rollback with explicit confirmations binds ONLY archive_A, uses backup --dryRun, never --drop or exec mongodb.
    rb = _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["rollback", pre020_snap, "--confirm-downgrade", "--confirm-db-downgrade"])
    assert "APP_TAG=0.1.0\n" in env_file.read_text(encoding="utf-8")
    assert "iptv_archive_A.archive.gz" in rb.stdout
    assert "iptv_archive_B.archive.gz" not in rb.stdout
    assert "--dryRun" in rb.stdout
    assert "--drop" not in rb.stdout
    assert "exec -T mongodb" not in rb.stdout

    # --skip-backup snapshot never associates any unrelated archive.
    _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["upgrade", "0.3.0", "--skip-backup"])
    skip_snap = sorted(p.name for p in (bundle / ".portable-history").iterdir() if p.is_dir() and p.name.endswith("-pre-0.3.0"))[-1]
    rb_skip = _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["rollback", skip_snap, "--confirm-downgrade"])
    assert "iptv_archive_A.archive.gz" not in rb_skip.stdout
    assert "iptv_archive_B.archive.gz" not in rb_skip.stdout
    assert "skipped backup" in rb_skip.stdout.lower()

    # Rollback from smart -> lite refuses to swallow asr stop failure.
    _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["enable-smart"])
    rb_asr_fail = _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["rollback", pre020_snap, "--confirm-downgrade"], {"STUB_STOP_ASR_FAIL": "1"}, check=False)
    assert rb_asr_fail.returncode != 0 and "COMPOSE_PROFILES=compact,ai\n" in env_file.read_text(encoding="utf-8")

    # Apple Silicon enforces linux/arm64 images across start, enable-smart, and upgrade.
    _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["disable-smart"])
    arm_env = {**env, "IPTV_PORTABLE_OS": "darwin", "IPTV_PORTABLE_ARCH": "arm64", "STUB_DOCKER_PLAT": "linux/arm64", "DOCKER_DEFAULT_PLATFORM": "linux/amd64"}
    arm_bad = _run_bundle_cmd(bash, bundle, bin_dir, arm_env, "iptv-pilot.sh", ["start"], {"STUB_IMAGE_PLATFORM": "linux/amd64"}, check=False)
    assert arm_bad.returncode != 0 and "linux/arm64" in arm_bad.stderr
    assert "IMAGE_INSPECT_PLATFORM=linux/arm64" in log_file.read_text(encoding="utf-8")
    arm_smart_bad = _run_bundle_cmd(bash, bundle, bin_dir, arm_env, "iptv-pilot.sh", ["enable-smart", "--skip-preflight"], {"STUB_IMAGE_PLATFORM": "linux/amd64"}, check=False)
    assert arm_smart_bad.returncode != 0 and "COMPOSE_PROFILES=compact\n" in env_file.read_text(encoding="utf-8")
    arm_up_bad = _run_bundle_cmd(bash, bundle, bin_dir, arm_env, "iptv-pilot.sh", ["upgrade", "0.4.0", "--skip-backup"], {"STUB_IMAGE_PLATFORM": "linux/amd64"}, check=False)
    assert arm_up_bad.returncode != 0 and "APP_TAG=0.1.0\n" in env_file.read_text(encoding="utf-8")
    arm_ok = _run_bundle_cmd(bash, bundle, bin_dir, arm_env, "iptv-pilot.sh", ["preflight"], {"STUB_IMAGE_PLATFORM": "linux/arm64"})
    assert "overridden to linux/arm64" in arm_ok.stdout

    # Stop never runs down -v.
    _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["stop"])
    assert "down -v" not in log_file.read_text(encoding="utf-8")


def test_allowlist_diagnostics_scrubs_urls_hosts_paths_ips_and_custom_env(tmp_path: Path):
    bash, bundle, bin_dir, _log, data_dir, _cpu, env = _setup_fixture(tmp_path)
    _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["start"])
    env_file = bundle / ".env.portable.local"
    pw = next(line.split("=", 1)[1] for line in env_file.read_text(encoding="utf-8").splitlines() if line.startswith("IPTV_DB_PASSWORD="))
    with env_file.open("a", encoding="utf-8") as fh:
        fh.write(
            "LLM_API_KEY=sk-test-secret-123\n"
            "SMTP_HOST=smtp.example.invalid\n"
            "SMTP_PASSWORD=mail-secret-456\n"
            "EPG_URLS=https://epg.private.invalid/guide.xml\n"
            "CUSTOM_PRIVATE_VAR=custom-leak-value-789\n"
        )

    diag = _run_bundle_cmd(bash, bundle, bin_dir, env, "iptv-pilot.sh", ["diagnose", "--lang", "en"])
    diag_files = list((data_dir / "diagnostics").glob("diag-*.txt"))
    assert len(diag_files) == 1
    diag_text = diag_files[0].read_text(encoding="utf-8")
    assert "Allowlist redacted diagnostic report saved" in diag.stdout
    assert "COMPOSE_PROFILES=compact" in diag_text
    assert "SMTP_PASSWORD=<set>" in diag_text
    assert "SMTP_HOST=<set>" in diag_text
    assert "omitted_non_allowlisted_keys=1" in diag_text
    assert "[URL_REDACTED]" in diag_text
    assert "[REDACTED]" in diag_text
    assert "[IP_REDACTED]" in diag_text
    assert "Common Issues & Remediation" in diag_text

    for forbidden in (
        pw,
        "sk-test-secret-123",
        "mail-secret-456",
        "supersecret",
        "user:pass",
        "tok123",
        "sig456",
        "smtp.example.invalid",
        "stream.example.invalid",
        "live/ch1.m3u8",
        "epg.private.invalid",
        "CUSTOM_PRIVATE_VAR",
        "custom-leak-value-789",
        "192.168.1.50",
        "\\1[REDACTED]",
    ):
        assert forbidden not in diag_text, f"Sensitive value leaked in diagnostic report: {forbidden}"


def test_portable_docs_list_batch2_experimental_and_pending_verification():
    zh = (ROOT / "docs" / "portable-install.md").read_text(encoding="utf-8")
    en = (ROOT / "docs" / "portable-install.en.md").read_text(encoding="utf-8")
    for text in (zh, en):
        assert "linux/amd64" in text
        assert "linux/arm64" in text
        assert "live-normalizer" in text
        assert "asr-intel" in text
        assert "2" in text and "4 GiB" in text
        assert "--dryRun" in text
        assert "--drop" in text
        assert "--lang" in text
    assert "第二批" in zh and "待验" in zh and "仅试验档" in zh
    assert "Batch 2" in en and "Pending real host" in en and "Experimental only" in en


def test_portable_host_isolation(tmp_path):
    bash, bundle, tools, _, data, _, env = _setup_fixture(tmp_path)
    _run_bundle_cmd(bash, bundle, tools, env, "iptv-pilot.sh", ["--mode", "lite", "config"], {
        "RECORDINGS_PATH": "./synthetic-outside-path", "MONGODB_SERVER_TAG": "0-synthetic",
        "WATCH_MEDIA_PATH": "./outside", "APP_TAG": "outside",
        "STUB_CHECK_ENV": "1", "DOCKER_CONTEXT": "synthetic",
    })
    saved = (bundle / ".env.portable.local").read_text()
    assert f"RECORDINGS_PATH={data.as_posix()}/recordings" in saved
    assert "MONGODB_SERVER_TAG=8.2.0-ubi9" in saved


def test_portable_transition_guards(tmp_path):
    bash, bundle, tools, log, data, _, env = _setup_fixture(tmp_path)
    live = bundle / ".env.portable.local"

    def run(args, **extra):
        log.write_text("")
        return _run_bundle_cmd(bash, bundle, tools, env, "iptv-pilot.sh", args, extra, check=False)

    def blocked(args, **extra):
        before = live.read_bytes()
        result = run(args, **extra)
        assert result.returncode != 0
        assert live.read_bytes() == before
        assert " stop asr" not in log.read_text()
        assert " up -d" not in log.read_text()

    assert run(["start"]).returncode == 0
    blocked(["enable-smart"], STUB_RECORDINGS_RUNNING="1")
    assert run(["enable-smart"]).returncode == 0
    history = bundle / ".portable-history"
    snap = (history / "latest").read_text().strip()
    rollback = ["rollback", snap]
    disable = ["disable-smart"]
    marker = data / ".iptv-storage-marker"
    moved = marker.rename(data / "detached")
    for args in (rollback, disable):
        blocked(args)
    moved.rename(marker)
    target = history / snap / "env.local"
    original = target.read_text()
    for key in ("STORAGE_MARKER_ID", "IPTV_DATA_DIR", "RECORDINGS_PATH"):
        target.write_text(original.replace(key + "=", key + "=invalid"), newline="\n")
        blocked(rollback)
    target.write_text(original, newline="\n")
    for args in (rollback, disable):
        blocked(args, STUB_IMAGE_PLATFORM="linux/arm64")
        blocked(args, STUB_RECORDINGS_QUEUED="1")
        before = live.read_bytes()
        assert run(args, STUB_HEALTH_FAIL="1").returncode != 0
        assert live.read_bytes() == before
        assert log.read_text().count(" up -d") == 2

    mongo = {"STUB_WEB_RUNNING": "none", "STUB_MONGO_RUNNING": "mongo-cid"}
    for args in (["upgrade", "0.2.0", "--skip-backup"], [*rollback, "--confirm-downgrade"]):
        blocked(args, STUB_PARTIAL="1")
        for code, output in [("2", ""), ("2", "0 0 0"), ("0", ""), ("0", "bad"),
                             ("0", "0 0"), ("0", "0 0 0\n1 0 0"), ("0", "0 0 0\n\n"), ("0", "0 1 0")]:
            blocked(args, **mongo, STUB_QUERY_EXIT=code, STUB_COUNTS=output)
            assert "exec -T mongodb mongosh --quiet --norc iptv_pilot" in log.read_text()
            assert "mongodb://" not in log.read_text()
        assert run(args, **mongo, STUB_COUNTS="0 0 0\n").returncode == 0


def test_portable_startup_recovery_and_mongo_target(tmp_path):
    bash, bundle, tools, log, _, _, env = _setup_fixture(tmp_path)
    live = bundle / ".env.portable.local"
    _run_bundle_cmd(bash, bundle, tools, env, "iptv-pilot.sh", ["--mode", "smart", "start"])
    before = live.read_bytes()
    log.write_text("")
    result = _run_bundle_cmd(bash, bundle, tools, env, "iptv-pilot.sh", ["disable-smart"],
                             {"STUB_FAIL_FIRST_UP": "1"}, check=False)
    assert result.returncode != 0
    assert live.read_bytes() == before
    assert log.read_text().count(" up -d") == 2

    mongo = {"STUB_WEB_RUNNING": "none", "STUB_MONGO_RUNNING": "mongo-cid", "STUB_COUNTS": "0 0 0"}
    live.write_bytes(before.replace(b"@mongodb:", b"@other.invalid:"))
    log.write_text("")
    result = _run_bundle_cmd(bash, bundle, tools, env, "iptv-pilot.sh", ["disable-smart"], mongo, check=False)
    assert result.returncode != 0
    assert "exec -T mongodb" not in log.read_text()
    assert " stop asr" not in log.read_text()
    live.write_bytes(before + b"MONGODB_DATABASE=synthetic_app\n")
    _run_bundle_cmd(bash, bundle, tools, env, "iptv-pilot.sh", ["disable-smart"], mongo)
    assert "mongosh --quiet --norc synthetic_app" in log.read_text()


def test_same_second_snapshots_are_distinct(tmp_path):
    bash, bundle, tools, _, _, _, env = _setup_fixture(tmp_path)
    clock = tools / "date"
    clock.write_text("#!/bin/bash\necho 20260101T000000Z\n", newline="\n")
    clock.chmod(0o755)
    history = bundle / ".portable-history"
    for _ in range(2):
        _run_bundle_cmd(bash, bundle, tools, env, "iptv-pilot.sh", ["backup"])
    snapshots = sorted(history.glob("20260101T000000Z-*-backup"))
    assert len(snapshots) == 2
    assert all((snap / "env.local").is_file() for snap in snapshots)
    assert (history / "latest").read_text().strip() == snapshots[-1].name

@pytest.mark.parametrize(("lang", "expected"), [("en", "en"), ("zh", "zh-CN")])
def test_portable_demo_locale(tmp_path: Path, lang: str, expected: str):
    bash, bundle, bin_dir, _, _, _, env = _setup_fixture(tmp_path)
    saved = bundle / ".env.portable-demo.local"
    other = "zh" if lang == "en" else "en"
    env["IPTV_PORTABLE_LANG"] = other
    env["DEMO_LOCALE"] = other

    def configure(language: str):
        _run_bundle_cmd(
            bash, bundle, bin_dir, env, "iptv-pilot.sh",
            ["--mode", "demo", "--lang", language, "config"],
        )

    configure(lang)
    lines = saved.read_text(encoding="utf-8").splitlines()
    locales = [line for line in lines if line.startswith("DEMO_LOCALE=")]
    assert locales == [f"DEMO_LOCALE={expected}"]
    # A saved choice and legacy files without a locale must both survive language changes.
    original = saved.read_bytes()
    configure(other)
    assert saved.read_bytes() == original
    legacy = original.replace(f"DEMO_LOCALE={expected}\n".encode(), b"")
    assert legacy != original
    saved.write_bytes(legacy)
    configure("en")
    assert saved.read_bytes() == legacy
