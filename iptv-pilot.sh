#!/bin/bash
# IPTVPilot portable launcher (Linux x86-64 & Apple Silicon macOS).
# Bash 3.2+ compatible; requires no host Python, Homebrew, GNU sed, or Git.
set -euo pipefail
cd "$(dirname "$0")"
export PATH="$HOME/.docker/bin:/Applications/Docker.app/Contents/Resources/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
umask 077

ROOT_DIR="$(pwd)"
MANIFEST_FILE="$ROOT_DIR/.portable-manifest.json"
DEFAULT_IMAGE="ghcr.io/karlazx/iptv-pilot"
DEFAULT_VERSION="0.1.0"
MIN_COMPOSE_VERSION="2.24.4"

usage() {
  cat <<'EOF'
Usage: ./iptv-pilot.sh [--mode lite|smart|demo] [demo] <command> [options]

Commands:
  preflight [--allow-low-spec]      Check Docker, Compose, OS/arch, CPU ISA, storage, ports, disk & RAM
  config                            Initialize env file (chmod 600) and validate Compose config
  start [--open] [--skip-preflight] [--allow-low-spec]
                                    Pull prebuilt GHCR images and start the selected mode
  stop                              Stop containers while preserving all data and recordings
  status                            Show mode, version, loopback URL, health, and container state
  diagnose                          Export a secret-redacted diagnostic report
  enable-smart [--allow-low-spec]   Upgrade a lite install to smart (SenseVoice CPU ASR + Watch)
  disable-smart                     Revert a smart install back to lite (preserves data)
  backup                            Snapshot env/manifest and run MongoDB backup archive
  upgrade <version> [--skip-backup] Backup, pin new image version, pull, start & health-check
  rollback [snapshot_id|latest]     Restore previous env/version snapshot and show restore command
EOF
}

fail() { printf 'FAIL: %s\n' "$*" >&2; exit 1; }
info() { printf '%s\n' "$*"; }

# Read a simple string key from .portable-manifest.json without jq or python.
manifest_get() {
  local key="$1" fallback="$2"
  if [ ! -f "$MANIFEST_FILE" ]; then
    printf '%s' "$fallback"
    return
  fi
  local val
  val=$(awk -v k="\"$key\"" '
    index($0, k) {
      sub(/^[^:]*:[ \t]*"/, "")
      sub(/".*$/, "")
      print
      exit
    }
  ' "$MANIFEST_FILE")
  if [ -n "$val" ]; then
    printf '%s' "$val"
  else
    printf '%s' "$fallback"
  fi
}

BUNDLE_VERSION="$(manifest_get version "$DEFAULT_VERSION")"
BUNDLE_IMAGE="$(manifest_get image_repo "$DEFAULT_IMAGE")"
BUNDLE_APP_TAG="$(manifest_get app_tag "$BUNDLE_VERSION")"
BUNDLE_AI_TAG="$(manifest_get ai_tag "${BUNDLE_VERSION}-ai")"

# Parse leading mode flags / positional demo shorthand.
mode="${IPTV_PORTABLE_MODE:-lite}"
while [ "$#" -gt 0 ]; do
  case "$1" in
    --mode)
      [ "$#" -ge 2 ] || fail "--mode requires lite, smart, or demo"
      mode="$2"
      shift 2
      ;;
    --mode=*)
      mode="${1#--mode=}"
      shift
      ;;
    demo)
      if [ "${action_seen:-0}" = "0" ]; then
        mode="demo"
        shift
      else
        break
      fi
      ;;
    -h|--help|help)
      usage
      exit 0
      ;;
    *)
      break
      ;;
  esac
done

case "$mode" in
  lite|smart|demo) ;;
  *) fail "Unsupported mode: $mode (expected lite, smart, or demo)" ;;
esac

action="${1:-start}"
if [ "$#" -gt 0 ]; then shift; fi

open_browser=false
skip_preflight=false
allow_low_spec=false
skip_backup=false
extra_args=()

while [ "$#" -gt 0 ]; do
  case "$1" in
    --open) open_browser=true; shift ;;
    --skip-preflight) skip_preflight=true; shift ;;
    --allow-low-spec) allow_low_spec=true; shift ;;
    --skip-backup) skip_backup=true; shift ;;
    -h|--help) usage; exit 0 ;;
    *) extra_args+=("$1"); shift ;;
  esac
done

# Do not inherit unrelated host/NAS overrides into portable runtime.
unset COMPOSE_PROFILES MONGODB_URI MONGODB_DATABASE IPTV_DB_USER IPTV_DB_PASSWORD
unset IPTV_PILOT_IMAGE IPTV_PILOT_AI_IMAGE APP_TAG IPTV_PILOT_AI_TAG WEB_PORT
unset ASR_TAG WEB_TAG BACKGROUND_TAG RECORDER_TAG ENCODER_TAG

data_root="${IPTV_DATA_DIR:-$ROOT_DIR/data/portable}"
history_dir="$ROOT_DIR/.portable-history"

if [ "$mode" = "demo" ]; then
  project="iptv-pilot-portable-demo"
  envfile="$ROOT_DIR/.env.portable-demo.local"
  default_port="5191"
  files=(-f docker-compose.yml -f docker-compose.demo.yml -f docker-compose.portable-demo.yml)
  default_profiles=""
else
  project="iptv-pilot-portable"
  envfile="$ROOT_DIR/.env.portable.local"
  default_port="5190"
  files=(-f docker-compose.yml -f docker-compose.portable.yml)
  if [ "$mode" = "smart" ]; then
    default_profiles="compact,ai"
  else
    default_profiles="compact"
  fi
fi

# Helpers for safe env file read/write (no GNU sed -i).
env_get() {
  local file="$1" key="$2" fallback="${3:-}"
  if [ ! -f "$file" ]; then
    printf '%s' "$fallback"
    return
  fi
  local line
  line=$(awk -v k="${key}=" 'index($0, k) == 1 { print substr($0, length(k) + 1); exit }' "$file")
  if [ -n "$line" ]; then
    printf '%s' "$line"
  else
    printf '%s' "$fallback"
  fi
}

env_set() {
  local file="$1" key="$2" val="$3"
  local tmp="${file}.tmp.$$"
  awk -v k="${key}=" -v v="$val" '
    BEGIN { updated = 0 }
    index($0, k) == 1 { print k v; updated = 1; next }
    { print }
    END { if (!updated) print k v }
  ' "$file" > "$tmp"
  chmod 600 "$tmp" 2>/dev/null || true
  mv "$tmp" "$file"
}

gen_password() {
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -hex 24
  else
    od -An -N24 -tx1 /dev/urandom | tr -d ' \n'
  fi
}

semver_ge() {
  local a="$1" b="$2"
  local a1 a2 a3 b1 b2 b3
  a="${a#v}"
  b="${b#v}"
  a="${a%%[-+]*}"
  b="${b%%[-+]*}"
  IFS=. read -r a1 a2 a3 <<< "$a"
  IFS=. read -r b1 b2 b3 <<< "$b"
  a1="${a1:-0}"; a2="${a2:-0}"; a3="${a3:-0}"
  b1="${b1:-0}"; b2="${b2:-0}"; b3="${b3:-0}"
  if [ "$a1" -gt "$b1" ]; then return 0; fi
  if [ "$a1" -lt "$b1" ]; then return 1; fi
  if [ "$a2" -gt "$b2" ]; then return 0; fi
  if [ "$a2" -lt "$b2" ]; then return 1; fi
  if [ "$a3" -ge "$b3" ]; then return 0; fi
  return 1
}

detect_os() {
  if [ -n "${IPTV_PORTABLE_OS:-}" ]; then
    printf '%s' "$IPTV_PORTABLE_OS" | tr '[:upper:]' '[:lower:]'
  else
    uname -s | tr '[:upper:]' '[:lower:]'
  fi
}

detect_arch() {
  if [ -n "${IPTV_PORTABLE_ARCH:-}" ]; then
    printf '%s' "$IPTV_PORTABLE_ARCH" | tr '[:upper:]' '[:lower:]'
  else
    uname -m | tr '[:upper:]' '[:lower:]'
  fi
}

detect_cpu_cores() {
  if [ -n "${IPTV_PORTABLE_CPU_CORES:-}" ]; then
    printf '%s' "$IPTV_PORTABLE_CPU_CORES"
    return
  fi
  if command -v nproc >/dev/null 2>&1; then
    nproc
  elif command -v sysctl >/dev/null 2>&1; then
    sysctl -n hw.ncpu 2>/dev/null || printf '0'
  else
    printf '0'
  fi
}

detect_mem_mib() {
  if [ -n "${IPTV_PORTABLE_MEM_MIB:-}" ]; then
    printf '%s' "$IPTV_PORTABLE_MEM_MIB"
    return
  fi
  if [ -r /proc/meminfo ]; then
    awk '/^MemTotal:/ { printf "%d", $2 / 1024; exit }' /proc/meminfo
  elif command -v sysctl >/dev/null 2>&1; then
    local bytes
    bytes=$(sysctl -n hw.memsize 2>/dev/null || printf '0')
    awk -v b="$bytes" 'BEGIN { printf "%d", b / 1048576 }'
  else
    printf '0'
  fi
}

detect_free_disk_gib() {
  if [ -n "${IPTV_PORTABLE_DISK_FREE_GIB:-}" ]; then
    printf '%s' "$IPTV_PORTABLE_DISK_FREE_GIB"
    return
  fi
  local probe_dir="$1"
  mkdir -p "$probe_dir" 2>/dev/null || probe_dir="$ROOT_DIR"
  df -Pk "$probe_dir" 2>/dev/null | awk 'NR==2 { printf "%d", $4 / 1048576 }'
}

check_port_in_use() {
  local port="$1"
  if [ -n "${IPTV_PORTABLE_PORT_IN_USE:-}" ]; then
    [ "$IPTV_PORTABLE_PORT_IN_USE" = "1" ] && return 0 || return 1
  fi
  if command -v lsof >/dev/null 2>&1; then
    lsof -iTCP:"$port" -sTCP:LISTEN -P -n >/dev/null 2>&1 && return 0 || return 1
  fi
  if command -v ss >/dev/null 2>&1; then
    ss -ltn 2>/dev/null | awk '{print $4}' | grep -Eq "[:.]${port}$" && return 0 || return 1
  fi
  return 1
}

init_env_if_missing() {
  if [ -e "$envfile" ]; then
    [ -s "$envfile" ] || fail "$envfile is empty; inspect before continuing."
    return 0
  fi
  local password ffmpeg_bin asr_backend watch_enabled
  password="$(gen_password)"
  local host_arch
  host_arch="$(detect_arch)"
  case "$host_arch" in
    arm64|aarch64) ffmpeg_bin="/usr/bin/ffmpeg" ;;
    *) ffmpeg_bin="auto" ;;
  esac
  if [ "$mode" = "smart" ]; then
    asr_backend="sherpa_sensevoice"
    watch_enabled="1"
  else
    asr_backend="mock"
    watch_enabled="0"
  fi
  (
    set -C
    cat > "$envfile" <<EOF
COMPOSE_PROFILES=$default_profiles
IPTV_PILOT_IMAGE=$BUNDLE_IMAGE
APP_TAG=$BUNDLE_APP_TAG
IPTV_PILOT_AI_IMAGE=$BUNDLE_IMAGE
IPTV_PILOT_AI_TAG=$BUNDLE_AI_TAG
WEB_PORT=$default_port
IPTV_DB_PASSWORD=$password
MONGODB_URI=mongodb://iptv_user:$password@mongodb:27017/iptv_pilot?authSource=iptv_pilot&replicaSet=rs0
IPTV_DATA_DIR=$data_root
M3U_DATA_PATH=$data_root/m3u
RECORDINGS_PATH=$data_root/recordings
LIVE_AUDIO_PATH=$data_root/live-audio
MEDIA_CACHE_PATH=$data_root/media-cache
MODELS_PATH=$data_root/models
BACKUP_PATH=$data_root/backup
MEDIA_CACHE_MAX_BYTES=2147483648
FFMPEG_BIN=$ffmpeg_bin
RECORDING_CONCURRENCY=1
RECORDING_MAX_PER_CHANNEL=1
RECORDING_ENCODE_ENABLED=false
RECORDING_ENCODE_BACKEND=cpu
ASR_BACKEND=$asr_backend
ASR_DEVICE=cpu
ASR_CPU_THREADS=2
LIVE_ASR_ENABLED=0
WATCH_ENABLED=$watch_enabled
LLM_PROVIDER=mock
PUSH_PROVIDER=none
EOF
  )
  chmod 600 "$envfile" 2>/dev/null || true
}

compose() {
  docker compose -p "$project" --env-file "$envfile" "${files[@]}" "$@"
}

redact_stream() {
  awk '
    {
      line = $0
      # Redact credentials in URLs: scheme://user:pass@host
      gsub(/:\/\/[^\/:@ \t]+:[^\/@ \t]+@/, "://[REDACTED]@", line)
      # Redact common sensitive query params (POSIX awk compatible, no \1 backreference)
      out = ""
      rest = line
      while (match(rest, /[?&](token|api_key|apikey|password|passwd|secret|accountinfo|auth|sig|signature)=[^& \t"]+/)) {
        prefix = substr(rest, 1, RSTART - 1)
        hit = substr(rest, RSTART, RLENGTH)
        eq = index(hit, "=")
        out = out prefix substr(hit, 1, eq) "[REDACTED]"
        rest = substr(rest, RSTART + RLENGTH)
      }
      line = out rest
      # Redact ENV-style secrets
      if (line ~ /^[A-Za-z0-9_]*(PASSWORD|PASSWD|TOKEN|SECRET|API_KEY|APIKEY|SMTP_)[A-Za-z0-9_]*=/) {
        sub(/=.*/, "=[REDACTED]", line)
      }
      print line
    }
  '
}

snapshot_state() {
  local tag="${1:-snapshot}"
  local stamp
  stamp="$(date -u +%Y%m%dT%H%M%SZ)-${tag}"
  local snap_dir="$history_dir/$stamp"
  mkdir -p "$snap_dir"
  if [ -f "$envfile" ]; then
    cp "$envfile" "$snap_dir/env.local"
    chmod 600 "$snap_dir/env.local" 2>/dev/null || true
  fi
  if [ -f "$MANIFEST_FILE" ]; then
    cp "$MANIFEST_FILE" "$snap_dir/manifest.json"
  fi
  printf '%s\n' "$stamp" > "$history_dir/latest"
  printf '%s' "$stamp"
}

run_preflight() {
  local check_mode="$mode"
  local failed=0
  local warned=0

  pf_pass() { printf '[PASS] %s\n' "$*"; }
  pf_warn() { warned=1; printf '[WARN] %s\n' "$*"; }
  pf_fail() { failed=1; printf '[FAIL] %s\n' "$*" >&2; }

  # 1. Docker CLI, daemon & Compose version
  if command -v docker >/dev/null 2>&1; then
    pf_pass "Docker CLI found"
  else
    pf_fail "Docker CLI not found. Install Docker Engine (Linux) or Docker Desktop (macOS)."
    return 1
  fi

  if docker info >/dev/null 2>&1; then
    pf_pass "Docker daemon is reachable"
  else
    pf_fail "Docker daemon is not running or unreachable."
    return 1
  fi

  local compose_ver
  compose_ver=$(docker compose version --short 2>/dev/null | head -n 1 | tr -d '[:space:]' || true)
  if [ -z "$compose_ver" ]; then
    pf_fail "Docker Compose v2 plugin not available (need >= $MIN_COMPOSE_VERSION)."
  elif semver_ge "$compose_ver" "$MIN_COMPOSE_VERSION"; then
    pf_pass "Docker Compose version $compose_ver (>= $MIN_COMPOSE_VERSION)"
  else
    pf_fail "Docker Compose version $compose_ver is older than required $MIN_COMPOSE_VERSION (needed for !override / !reset)."
  fi

  # 2. OS & CPU architecture + 3. MongoDB 8.2 ISA check
  local os arch
  os="$(detect_os)"
  arch="$(detect_arch)"
  case "${os}/${arch}" in
    linux/x86_64|linux/amd64)
      pf_pass "Host platform linux/amd64 (Tier 1)"
      local cpuinfo="${IPTV_PORTABLE_CPUINFO_FILE:-/proc/cpuinfo}"
      if [ -r "$cpuinfo" ]; then
        if tr -d '\r' < "$cpuinfo" | grep -Eqi '^flags[[:blank:]]*:([[:blank:]]*|.*[[:blank:]])avx([[:blank:]]|$)'; then
          pf_pass "CPU exposes AVX (compatible with MongoDB 8.2)"
        else
          pf_fail "CPU does not expose AVX flag required by MongoDB 8.2 on x86-64."
        fi
      else
        pf_warn "Could not read $cpuinfo to verify AVX instruction set."
      fi
      ;;
    darwin/arm64|darwin/aarch64)
      pf_pass "Host platform darwin/arm64 (Apple Silicon, Tier 1)"
      local docker_plat
      docker_plat=$(docker info --format '{{.OSType}}/{{.Architecture}}' 2>/dev/null || printf '')
      case "$docker_plat" in
        linux/arm64|linux/aarch64) pf_pass "Docker engine reports $docker_plat" ;;
        "") pf_warn "Could not read Docker engine architecture." ;;
        *) pf_fail "Expected linux/arm64 Docker engine on Apple Silicon, got $docker_plat." ;;
      esac
      ;;
    linux/arm64|linux/aarch64)
      pf_warn "Host platform linux/arm64 is Batch 2 (not yet verified on real hardware)."
      ;;
    *)
      pf_fail "Unsupported platform ${os}/${arch}. Tier 1 targets Linux x86-64 and Apple Silicon macOS."
      ;;
  esac

  # 4. Storage path & write permissions (no recursive chmod!)
  local storage_target="$data_root"
  if [ "$check_mode" = "demo" ]; then
    storage_target="$ROOT_DIR"
  fi
  if mkdir -p "$storage_target" 2>/dev/null; then
    local probe="$storage_target/.iptv-write-test.$$"
    if ( : > "$probe" ) 2>/dev/null; then
      rm -f "$probe"
      pf_pass "Storage path is writable: $storage_target"
    else
      pf_fail "Storage path is not writable: $storage_target"
    fi
  else
    pf_fail "Cannot create storage directory: $storage_target"
  fi

  # 5. Port availability (loopback WEB_PORT)
  local web_port
  web_port="$(env_get "$envfile" WEB_PORT "$default_port")"
  if check_port_in_use "$web_port"; then
    local owned=""
    if [ -f "$envfile" ]; then
      owned=$(compose port web 8080 2>/dev/null || true)
    fi
    if [ -n "$owned" ]; then
      pf_pass "Loopback port $web_port is already bound by this project ($owned)"
    else
      pf_fail "Port 127.0.0.1:$web_port is already in use. Change WEB_PORT in $envfile."
    fi
  else
    pf_pass "Loopback port 127.0.0.1:$web_port is available"
  fi

  # 6. Disk free space
  local min_disk=10
  if [ "$check_mode" = "demo" ]; then min_disk=2; fi
  if [ "$check_mode" = "smart" ]; then min_disk=15; fi
  local free_gib
  free_gib="$(detect_free_disk_gib "$storage_target")"
  if [ -n "$free_gib" ] && [ "$free_gib" -ge 0 ] 2>/dev/null; then
    if [ "$free_gib" -lt "$min_disk" ]; then
      pf_fail "Free disk space ${free_gib} GiB is below required ${min_disk} GiB for mode '$check_mode'."
    else
      pf_pass "Free disk space ${free_gib} GiB (>= ${min_disk} GiB for mode '$check_mode')"
    fi
  else
    pf_warn "Could not determine free disk space for $storage_target."
  fi

  # 7. CPU & RAM experimental 2C/4GiB advisory
  local cores mem_mib
  cores="$(detect_cpu_cores)"
  mem_mib="$(detect_mem_mib)"
  if [ "${cores:-0}" -gt 0 ] 2>/dev/null && [ "${mem_mib:-0}" -gt 0 ] 2>/dev/null; then
    if [ "$cores" -le 2 ] || [ "$mem_mib" -le 4096 ]; then
      pf_warn "Low-spec host detected (${cores} vCPU / ${mem_mib} MiB RAM): 2C/4GiB is EXPERIMENTAL (Lite single-channel only)."
      if [ "$check_mode" = "smart" ] && [ "$allow_low_spec" != "true" ]; then
        pf_fail "Smart/AI mode is blocked on 2C/4GiB hosts unless --allow-low-spec is explicitly passed."
      fi
    else
      pf_pass "Host resources ${cores} vCPU / ${mem_mib} MiB RAM"
    fi
  else
    pf_warn "Could not detect host CPU/RAM capacity."
  fi

  if [ "$failed" -ne 0 ]; then
    return 1
  fi
  if [ "$warned" -ne 0 ]; then
    info "Preflight completed with warnings."
  else
    info "Preflight passed."
  fi
  return 0
}

ensure_data_dirs() {
  [ "$mode" = "demo" ] && return 0
  mkdir -p "$data_root/m3u/epg" "$data_root/recordings" "$data_root/live-audio" "$data_root/media-cache" "$data_root/models" "$data_root/backup" "$data_root/diagnostics"
  if [ ! -e "$data_root/m3u/epg/epg.xml" ]; then
    printf '%s\n' '<tv></tv>' > "$data_root/m3u/epg/epg.xml"
  fi
}

health_check() {
  local port="$1"
  local url="http://127.0.0.1:${port}/health"
  curl --noproxy '*' --fail --silent --show-error "$url" >/dev/null
}

open_url() {
  local url="$1"
  if [ "$open_browser" != "true" ]; then return 0; fi
  if command -v open >/dev/null 2>&1; then
    open "$url" >/dev/null 2>&1 || true
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$url" >/dev/null 2>&1 || true
  fi
}

case "$action" in
  preflight)
    run_preflight
    ;;

  config)
    init_env_if_missing
    compose config --quiet
    compose config --services
    ;;

  start)
    if [ "$skip_preflight" != "true" ]; then
      run_preflight
    fi
    init_env_if_missing
    ensure_data_dirs
    compose config --quiet
    local_port="$(env_get "$envfile" WEB_PORT "$default_port")"
    if [ "$mode" = "demo" ]; then
      compose pull --policy missing mongodb demo-streams demo-seed web recorder encoder background
    elif [ "$mode" = "smart" ]; then
      compose pull --policy missing mongodb web recorder encoder background asr
      compose run --rm --no-deps -T asr python -m scripts.fetch_sensevoice_models
    else
      compose pull --policy missing mongodb web recorder encoder background
    fi
    compose up -d --no-build --wait --wait-timeout 180
    health_check "$local_port"
    url="http://127.0.0.1:${local_port}/"
    info "IPTVPilot ($mode) ready at $url"
    open_url "$url"
    ;;

  stop)
    [ -f "$envfile" ] || fail "Env file not found: $envfile"
    compose stop
    info "Stopped $project. Recordings and MongoDB data are preserved."
    ;;

  status)
    [ -f "$envfile" ] || fail "Env file not found: $envfile"
    local_port="$(env_get "$envfile" WEB_PORT "$default_port")"
    app_tag="$(env_get "$envfile" APP_TAG "$BUNDLE_APP_TAG")"
    profiles_val="$(env_get "$envfile" COMPOSE_PROFILES "$default_profiles")"
    info "Mode: $mode | Project: $project | Version: $app_tag | Profiles: ${profiles_val:-demo}"
    info "URL: http://127.0.0.1:${local_port}/"
    if health_check "$local_port" 2>/dev/null; then
      info "Health: OK"
    else
      info "Health: unreachable"
    fi
    compose ps -a
    if [ -d "$data_root" ]; then
      du -sh "$data_root" 2>/dev/null || true
    fi
    ;;

  diagnose)
    diag_dir="$data_root/diagnostics"
    mkdir -p "$diag_dir"
    diag_file="$diag_dir/diag-$(date -u +%Y%m%dT%H%M%SZ).txt"
    {
      printf '=== IPTVPilot Redacted Diagnostics ===\n'
      printf 'Timestamp: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
      printf 'Mode: %s\nProject: %s\nBundle version: %s\n' "$mode" "$project" "$BUNDLE_VERSION"
      printf 'OS/Arch: %s/%s\n' "$(detect_os)" "$(detect_arch)"
      printf 'CPU/RAM: %s vCPU / %s MiB\n' "$(detect_cpu_cores)" "$(detect_mem_mib)"
      printf 'Docker: %s\n' "$(docker --version 2>/dev/null || printf 'unavailable')"
      printf 'Compose: %s\n' "$(docker compose version --short 2>/dev/null || printf 'unavailable')"
      printf '\n--- Preflight ---\n'
      run_preflight 2>&1 || true
      printf '\n--- Redacted Env ---\n'
      if [ -f "$envfile" ]; then
        redact_stream < "$envfile"
      else
        printf '(env file not initialized)\n'
      fi
      printf '\n--- Containers ---\n'
      if [ -f "$envfile" ]; then
        compose ps -a 2>&1 | redact_stream || true
        printf '\n--- Recent Logs (tail 80, redacted) ---\n'
        compose logs --no-color --tail=80 2>&1 | redact_stream || true
      fi
    } > "$diag_file"
    chmod 600 "$diag_file" 2>/dev/null || true
    info "Redacted diagnostic report saved: $diag_file"
    info "Secrets (passwords, tokens, API keys, SMTP settings, URL credentials) were scrubbed."
    ;;

  enable-smart)
    [ "$mode" != "demo" ] || fail "Cannot enable smart mode on isolated demo environment."
    mode="smart"
    if [ "$skip_preflight" != "true" ]; then
      run_preflight
    fi
    init_env_if_missing
    snap="$(snapshot_state before-smart)"
    env_set "$envfile" COMPOSE_PROFILES "compact,ai"
    env_set "$envfile" ASR_BACKEND "sherpa_sensevoice"
    env_set "$envfile" WATCH_ENABLED "1"
    ensure_data_dirs
    compose pull --policy missing asr
    compose run --rm --no-deps -T asr python -m scripts.fetch_sensevoice_models
    compose up -d --no-build --wait --wait-timeout 180
    info "Upgraded to smart mode (snapshot: $snap)."
    ;;

  disable-smart)
    [ "$mode" != "demo" ] || fail "Cannot disable smart mode on isolated demo environment."
    [ -f "$envfile" ] || fail "Env file not found: $envfile"
    snap="$(snapshot_state before-lite)"
    env_set "$envfile" COMPOSE_PROFILES "compact"
    env_set "$envfile" ASR_BACKEND "mock"
    env_set "$envfile" WATCH_ENABLED "0"
    compose stop asr 2>/dev/null || true
    compose up -d --no-build --wait --wait-timeout 180
    info "Reverted to lite mode; data preserved (snapshot: $snap)."
    ;;

  backup)
    [ "$mode" != "demo" ] || fail "Backup is for lite/smart installs."
    init_env_if_missing
    ensure_data_dirs
    snap="$(snapshot_state backup)"
    compose --profile maintenance run --rm backup
    info "Backup complete (snapshot: $snap, archives under $data_root/backup)."
    ;;

  upgrade)
    target_ver="${extra_args[0]:-}"
    [ -n "$target_ver" ] || fail "Usage: ./iptv-pilot.sh upgrade <version> [--skip-backup]"
    target_ver="${target_ver#v}"
    printf '%s' "$target_ver" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+([-.][A-Za-z0-9.]+)?$' || fail "Invalid version tag: $target_ver"
    [ "$mode" != "demo" ] || fail "Use a fresh portable bundle to run a new demo version."
    init_env_if_missing
    if [ "$skip_preflight" != "true" ]; then
      run_preflight
    fi
    snap="$(snapshot_state "pre-${target_ver}")"
    if [ "$skip_backup" != "true" ]; then
      ensure_data_dirs
      compose --profile maintenance run --rm backup
    fi
    env_set "$envfile" APP_TAG "$target_ver"
    env_set "$envfile" IPTV_PILOT_AI_TAG "${target_ver}-ai"
    local_profiles="$(env_get "$envfile" COMPOSE_PROFILES "$default_profiles")"
    if printf '%s' "$local_profiles" | grep -q 'ai'; then
      compose pull --policy missing mongodb web recorder encoder background asr
    else
      compose pull --policy missing mongodb web recorder encoder background
    fi
    compose up -d --no-build --wait --wait-timeout 180
    local_port="$(env_get "$envfile" WEB_PORT "$default_port")"
    if ! health_check "$local_port"; then
      fail "Upgrade health check failed! Run: ./iptv-pilot.sh rollback $snap"
    fi
    info "Upgraded to version $target_ver (rollback snapshot: $snap)."
    ;;

  rollback)
    [ "$mode" != "demo" ] || fail "Rollback is for lite/smart installs."
    target_snap="${extra_args[0]:-latest}"
    if [ "$target_snap" = "latest" ]; then
      [ -f "$history_dir/latest" ] || fail "No rollback snapshot found in $history_dir."
      target_snap="$(tr -d '[:space:]' < "$history_dir/latest")"
    fi
    snap_env="$history_dir/$target_snap/env.local"
    [ -f "$snap_env" ] || fail "Snapshot not found: $target_snap"
    cp "$snap_env" "$envfile"
    chmod 600 "$envfile" 2>/dev/null || true
    prev_tag="$(env_get "$envfile" APP_TAG "$BUNDLE_APP_TAG")"
    compose up -d --no-build --wait --wait-timeout 180
    local_port="$(env_get "$envfile" WEB_PORT "$default_port")"
    health_check "$local_port"
    info "Rolled back to snapshot $target_snap (APP_TAG=$prev_tag)."
    latest_archive="$(ls -1t "$data_root"/backup/iptv_*.archive.gz 2>/dev/null | head -n 1 || true)"
    if [ -n "$latest_archive" ]; then
      info "Database was NOT dropped automatically. To restore the matching archive manually:"
      info "  docker compose -p $project --env-file $envfile exec -T mongodb mongorestore --gzip --archive=/data/backup/$(basename "$latest_archive") --drop"
    fi
    ;;

  *)
    usage >&2
    fail "Unknown command: $action"
    ;;
esac
