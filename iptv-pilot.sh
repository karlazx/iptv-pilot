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
DEFAULT_MONGODB_TAG="8.2.0-ubi9"
MIN_COMPOSE_VERSION="2.24.4"

# Normalize language tag: zh* -> zh, everything else -> en.
normalize_lang() {
  local raw
  raw="$(printf '%s' "${1:-}" | tr '[:upper:]' '[:lower:]')"
  case "$raw" in
    zh|zh[-_.]*) printf 'zh' ;;
    en|en[-_.]*) printf 'en' ;;
    *) printf '' ;;
  esac
}

detect_system_lang() {
  local candidate=""
  for var_val in "${IPTV_PORTABLE_LANG:-}" "${LC_ALL:-}" "${LC_MESSAGES:-}" "${LANG:-}"; do
    candidate="$(normalize_lang "$var_val")"
    if [ -n "$candidate" ]; then
      printf '%s' "$candidate"
      return
    fi
  done
  if [ "$(uname -s | tr '[:upper:]' '[:lower:]')" = "darwin" ] && command -v defaults >/dev/null 2>&1; then
    candidate="$(normalize_lang "$(defaults read -g AppleLocale 2>/dev/null || true)")"
    if [ -n "$candidate" ]; then
      printf '%s' "$candidate"
      return
    fi
  fi
  printf 'en'
}

UI_LANG="$(detect_system_lang)"
t_msg() {
  if [ "$UI_LANG" = "zh" ]; then
    printf '%s' "$1"
  else
    printf '%s' "$2"
  fi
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
BUNDLE_MONGODB_TAG="$(manifest_get mongodb_tag "$DEFAULT_MONGODB_TAG")"

usage() {
  if [ "$UI_LANG" = "zh" ]; then
    cat <<'EOF'
用法: ./iptv-pilot.sh [--mode lite|smart|demo] [--lang zh|en] [demo] <命令> [选项]

命令:
  preflight [--allow-low-spec]      预检 Docker、Compose、架构、指令集、存储、端口、空间与内存
  config                            初始化配置（chmod 600）并校验 Compose 配置
  start [--open] [--skip-preflight] [--allow-low-spec]
                                    拉取预构建镜像、校验平台并启动所选模式
  stop                              仅停止容器，保留全部录像与数据库卷
  status                            查看模式、版本、回环地址、健康状态与容器状态
  diagnose                          导出白名单脱敏诊断报告与常见故障建议
  enable-smart [--allow-low-spec]   按需将 lite 升级为 smart（拉取与下载模型成功后再切换配置）
  disable-smart                     将 smart 切回 lite（先确认 asr 已停止，保留数据）
  backup                            生成快照并运行 backup 容器创建绑定归档
  upgrade <版本> [--skip-backup] [--confirm-downgrade] [--confirm-db-downgrade]
                                    检查在途录制与兼容性，备份、拉取并校验后再切换版本
  rollback [快照名|latest] [--confirm-downgrade] [--confirm-db-downgrade]
                                    检查在途录制与兼容性，停用不需要的 asr 并显示绑定归档核对方式

通用选项:
  --lang zh|en                      显式切换输出与诊断语言（默认跟随系统语言）
  --mode lite|smart|demo            显式指定模式（须与已保存配置一致）
EOF
  else
    cat <<'EOF'
Usage: ./iptv-pilot.sh [--mode lite|smart|demo] [--lang zh|en] [demo] <command> [options]

Commands:
  preflight [--allow-low-spec]      Check Docker, Compose, OS/arch, CPU ISA, storage, ports, disk & RAM
  config                            Initialize env file (chmod 600) and validate Compose config
  start [--open] [--skip-preflight] [--allow-low-spec]
                                    Pull prebuilt GHCR images, verify platform, and start selected mode
  stop                              Stop containers while preserving all data and recordings
  status                            Show mode, version, loopback URL, health, and container state
  diagnose                          Export a whitelist-first redacted diagnostic report & hints
  enable-smart [--allow-low-spec]   Upgrade lite -> smart (switches config only after pull/model fetch succeed)
  disable-smart                     Revert smart -> lite (stops asr cleanly first; preserves data)
  backup                            Snapshot state and run backup container with bound archive metadata
  upgrade <version> [--skip-backup] [--confirm-downgrade] [--confirm-db-downgrade]
                                    Guard active recordings & compatibility; pull/verify before switching env
  rollback [snapshot_id|latest] [--confirm-downgrade] [--confirm-db-downgrade]
                                    Guard active recordings & compatibility; stop asr if needed & show bound archive checks

Global options:
  --lang zh|en                      Override launcher/diagnostic language (defaults to system locale)
  --mode lite|smart|demo            Specify mode explicitly (must match saved configuration)
EOF
  fi
}

# Parse all flags before and after the subcommand so --lang works anywhere.
mode="lite"
mode_explicit=false
if [ -n "${IPTV_PORTABLE_MODE:-}" ]; then
  mode="$IPTV_PORTABLE_MODE"
  mode_explicit=true
fi

show_help=false
open_browser=false
skip_preflight=false
allow_low_spec=false
skip_backup=false
confirm_downgrade=false
confirm_db_downgrade=false
action=""
extra_args=()

while [ "$#" -gt 0 ]; do
  case "$1" in
    --mode)
      [ "$#" -ge 2 ] || fail "$(t_msg "--mode 需要指定 lite、smart 或 demo。" "--mode requires lite, smart, or demo.")"
      mode="$2"
      mode_explicit=true
      shift 2
      ;;
    --mode=*)
      mode="${1#--mode=}"
      mode_explicit=true
      shift
      ;;
    --lang)
      [ "$#" -ge 2 ] || fail "$(t_msg "--lang 需要指定 zh 或 en。" "--lang requires zh or en.")"
      norm="$(normalize_lang "$2")"
      [ -n "$norm" ] || fail "$(t_msg "不支持的语言: $2（仅支持 zh / en）。" "Unsupported language: $2 (expected zh or en).")"
      UI_LANG="$norm"
      shift 2
      ;;
    --lang=*)
      raw_lang="${1#--lang=}"
      norm="$(normalize_lang "$raw_lang")"
      [ -n "$norm" ] || fail "$(t_msg "不支持的语言: $raw_lang（仅支持 zh / en）。" "Unsupported language: $raw_lang (expected zh or en).")"
      UI_LANG="$norm"
      shift
      ;;
    --open) open_browser=true; shift ;;
    --skip-preflight) skip_preflight=true; shift ;;
    --allow-low-spec) allow_low_spec=true; shift ;;
    --skip-backup) skip_backup=true; shift ;;
    --confirm-downgrade) confirm_downgrade=true; shift ;;
    --confirm-db-downgrade) confirm_db_downgrade=true; shift ;;
    -h|--help|help) show_help=true; shift ;;
    demo)
      if [ -z "$action" ]; then
        mode="demo"
        mode_explicit=true
      else
        extra_args+=("$1")
      fi
      shift
      ;;
    *)
      if [ -z "$action" ]; then
        action="$1"
      else
        extra_args+=("$1")
      fi
      shift
      ;;
  esac
done

if [ "$show_help" = "true" ]; then
  usage
  exit 0
fi

action="${action:-start}"

case "$mode" in
  lite|smart|demo) ;;
  *) fail "$(t_msg "不支持的模式: $mode（仅支持 lite、smart 或 demo）。" "Unsupported mode: $mode (expected lite, smart, or demo).")" ;;
esac

# Capture shell-supplied values before clearing unrelated host overrides.
orig_docker_default_platform="${DOCKER_DEFAULT_PLATFORM:-}"
data_dir_explicit=false
if [ -n "${IPTV_DATA_DIR:-}" ]; then
  data_dir_explicit=true
fi
data_root="${IPTV_DATA_DIR:-$ROOT_DIR/data/portable}"

# Do not inherit unrelated host/NAS overrides into portable runtime.
unset COMPOSE_PROFILES COMPOSE_ENV_FILES COMPOSE_FILE
# Compose gives exported shell variables precedence over --env-file.
managed_keys="$(awk '
  { while (match($0, /[$][{][A-Z][A-Z0-9_]*/)) {
      print substr($0, RSTART+2, RLENGTH-2)
      $0 = substr($0, RSTART+RLENGTH)
  } }
' docker-compose.yml docker-compose.portable.yml docker-compose.demo.yml docker-compose.portable-demo.yml)"
for key in $managed_keys; do
  case "$key" in IPTV_DATA_DIR|DOCKER_*) continue ;; esac
  unset "$key"
done

history_dir="$ROOT_DIR/.portable-history"

if [ "$mode" = "demo" ]; then
  project="iptv-pilot-portable-demo"
  envfile="$ROOT_DIR/.env.portable-demo.local"
  default_port="5191"
  files=(-f docker-compose.yml -f docker-compose.demo.yml -f docker-compose.portable-demo.yml)
  default_profiles="compact"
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

has_profile() {
  local list target
  list="$(printf '%s' "${1:-}" | tr -d '[:space:]')"
  target="$2"
  case ",$list," in
    *,"$target",*) return 0 ;;
    *) return 1 ;;
  esac
}

gen_hex() {
  local bytes="${1:-24}"
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -hex "$bytes"
  else
    od -An -N"$bytes" -tx1 /dev/urandom | tr -d ' \n'
  fi
}

gen_password() {
  gen_hex 24
}

sha256_file() {
  local target="$1"
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$target" | awk '{print $1}'
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$target" | awk '{print $1}'
  elif command -v openssl >/dev/null 2>&1; then
    openssl dgst -sha256 "$target" | awk '{print $NF}'
  else
    printf ''
  fi
}

semver_parse_core() {
  local v="${1#v}"
  local core="${v%%[-+]*}"
  local p1 p2 p3
  IFS=. read -r p1 p2 p3 <<< "$core"
  p1="${p1:-0}"; p2="${p2:-0}"; p3="${p3:-0}"
  printf '%s %s %s' "$p1" "$p2" "$p3"
}

semver_ge() {
  local a1 a2 a3 b1 b2 b3
  read -r a1 a2 a3 <<< "$(semver_parse_core "$1")"
  read -r b1 b2 b3 <<< "$(semver_parse_core "$2")"
  if [ "$a1" -gt "$b1" ]; then return 0; fi
  if [ "$a1" -lt "$b1" ]; then return 1; fi
  if [ "$a2" -gt "$b2" ]; then return 0; fi
  if [ "$a2" -lt "$b2" ]; then return 1; fi
  if [ "$a3" -ge "$b3" ]; then return 0; fi
  return 1
}

semver_gt() {
  local raw_a="${1#v}" raw_b="${2#v}"
  local a1 a2 a3 b1 b2 b3
  read -r a1 a2 a3 <<< "$(semver_parse_core "$raw_a")"
  read -r b1 b2 b3 <<< "$(semver_parse_core "$raw_b")"
  if [ "$a1" -gt "$b1" ]; then return 0; fi
  if [ "$a1" -lt "$b1" ]; then return 1; fi
  if [ "$a2" -gt "$b2" ]; then return 0; fi
  if [ "$a2" -lt "$b2" ]; then return 1; fi
  if [ "$a3" -gt "$b3" ]; then return 0; fi
  if [ "$a3" -lt "$b3" ]; then return 1; fi
  # Same numeric core: release (no -pre) > prerelease (-pre).
  case "$raw_a" in
    *-*)
      case "$raw_b" in
        *-*) [ "$raw_a" \> "$raw_b" ] ;;
        *) return 1 ;;
      esac
      ;;
    *)
      case "$raw_b" in
        *-*) return 0 ;;
        *) return 1 ;;
      esac
      ;;
  esac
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

normalize_platform() {
  local raw
  raw="$(printf '%s' "${1:-}" | tr '[:upper:]' '[:lower:]' | tr -d '[:space:]')"
  case "$raw" in
    linux/aarch64) printf 'linux/arm64' ;;
    linux/x86_64) printf 'linux/amd64' ;;
    *) printf '%s' "$raw" ;;
  esac
}

expected_docker_platform() {
  local os arch
  os="$(detect_os)"
  arch="$(detect_arch)"
  case "${os}/${arch}" in
    linux/x86_64|linux/amd64) printf 'linux/amd64' ;;
    darwin/arm64|darwin/aarch64|linux/arm64|linux/aarch64) printf 'linux/arm64' ;;
    *) printf '' ;;
  esac
}

arm64_env_override_warn=0
case "$(detect_os)/$(detect_arch)" in
  darwin/arm64|darwin/aarch64)
    if [ -n "$orig_docker_default_platform" ]; then
      norm_env_plat="$(normalize_platform "$orig_docker_default_platform")"
      if [ "$norm_env_plat" != "linux/arm64" ]; then
        arm64_env_override_warn=1
      fi
    fi
    export DOCKER_DEFAULT_PLATFORM=linux/arm64
    ;;
esac

# Reconcile requested --mode with existing saved env file so status/start never drift.
reconcile_mode_with_env() {
  if [ ! -f "$envfile" ]; then
    return 0
  fi
  local saved_profiles saved_mode
  saved_profiles="$(env_get "$envfile" COMPOSE_PROFILES "")"
  if [ "$mode" = "demo" ]; then
    if ! has_profile "$saved_profiles" "compact"; then
      case "$action" in
        preflight|diagnose) ;;
        *) fail "$(t_msg "Demo 配置缺少 compact profile（COMPOSE_PROFILES），无法启动后台调度 background。请更新 .env.portable-demo.local 中的 COMPOSE_PROFILES=compact 或移除后重新初始化。" "Demo env is missing the compact profile (COMPOSE_PROFILES), so background scheduling would not start. Set COMPOSE_PROFILES=compact in .env.portable-demo.local or remove the file to re-initialize.")" ;;
      esac
    fi
    return 0
  fi

  if [ "$data_dir_explicit" = "false" ]; then
    data_root="$(env_get "$envfile" IPTV_DATA_DIR "$ROOT_DIR/data/portable")"
  fi

  if has_profile "$saved_profiles" "ai"; then
    saved_mode="smart"
  else
    saved_mode="lite"
  fi

  if [ "$mode_explicit" = "false" ]; then
    mode="$saved_mode"
    if [ "$mode" = "smart" ]; then
      default_profiles="compact,ai"
    else
      default_profiles="compact"
    fi
    return 0
  fi

  if [ "$mode" != "$saved_mode" ]; then
    case "$action" in
      preflight|diagnose|enable-smart|disable-smart)
        return 0
        ;;
      *)
        if [ "$saved_mode" = "lite" ] && [ "$mode" = "smart" ]; then
          fail "$(t_msg "当前已保存配置为 lite 模式，不能直接用 --mode smart 运行 $action；请执行 ./iptv-pilot.sh enable-smart 升级。" "Saved configuration is lite mode; cannot run '$action' with --mode smart. Run ./iptv-pilot.sh enable-smart to upgrade.")"
        else
          fail "$(t_msg "当前已保存配置为 smart 模式，不能直接用 --mode lite 运行 $action；请执行 ./iptv-pilot.sh disable-smart 切回。" "Saved configuration is smart mode; cannot run '$action' with --mode lite. Run ./iptv-pilot.sh disable-smart to revert.")"
        fi
        ;;
    esac
  fi
}

reconcile_mode_with_env

# Single-process awk AVX scan (zero pipe, zero SIGPIPE even on 12,000+ line cpuinfo under pipefail).
cpuinfo_has_avx() {
  local file="$1"
  awk '
    BEGIN { found = 0 }
    {
      sub(/\r$/, "")
      line = tolower($0)
      if (line ~ /^flags[ \t]*:/) {
        sub(/^flags[ \t]*:[ \t]*/, "", line)
        n = split(line, parts, /[ \t]+/)
        for (i = 1; i <= n; i++) {
          if (parts[i] == "avx") { found = 1; exit 0 }
        }
      }
    }
    END { exit(found ? 0 : 1) }
  ' "$file"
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

is_default_data_root() {
  [ "$data_root" = "$ROOT_DIR/data/portable" ]
}

dir_is_writable() {
  local target="$1"
  [ -d "$target" ] || return 1
  local probe="$target/.iptv-write-test.$$"
  if ( : > "$probe" ) 2>/dev/null; then
    rm -f "$probe"
    return 0
  fi
  return 1
}

# Never create missing mount points while probing disk space.
detect_free_disk_gib() {
  if [ -n "${IPTV_PORTABLE_DISK_FREE_GIB:-}" ]; then
    printf '%s' "$IPTV_PORTABLE_DISK_FREE_GIB"
    return
  fi
  local probe_dir="$1"
  if [ -d "$probe_dir" ]; then
    df -Pk "$probe_dir" 2>/dev/null | awk 'NR==2 { printf "%d", $4 / 1048576 }'
  elif is_default_data_root && [ -d "$ROOT_DIR" ]; then
    df -Pk "$ROOT_DIR" 2>/dev/null | awk 'NR==2 { printf "%d", $4 / 1048576 }'
  else
    printf ''
  fi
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
    ss -ltn 2>/dev/null | awk -v p="$port" '{ if ($4 ~ ("[:.]" p "$")) found=1 } END { exit(found ? 0 : 1) }' && return 0 || return 1
  fi
  return 1
}

# Validate storage path & prevent silently creating directories on system disk when a mount is missing.
validate_storage_path() {
  local silent="${1:-0}"
  local _err=""
  if [ "$mode" = "demo" ]; then
    if ! dir_is_writable "$ROOT_DIR"; then
      _err="$(t_msg "安装包目录不可写: $ROOT_DIR" "Bundle directory is not writable: $ROOT_DIR")"
      [ "$silent" = "1" ] || printf '%s\n' "$_err" >&2
      return 1
    fi
    return 0
  fi

  local initialized="0" expected_marker=""
  if [ -f "$envfile" ]; then
    initialized="$(env_get "$envfile" STORAGE_INIT "0")"
    expected_marker="$(env_get "$envfile" STORAGE_MARKER_ID "")"
  fi

  if [ "$initialized" = "1" ]; then
    if [ ! -d "$data_root" ]; then
      _err="$(t_msg "已初始化的存储目录不存在（可能外置盘掉线或挂载丢失）: $data_root。启动器已拒绝自动 mkdir，防止写入系统盘。" "Initialized storage directory is missing (external disk or mount may be detached): $data_root. Refusing to mkdir onto the system disk.")"
      [ "$silent" = "1" ] || printf '%s\n' "$_err" >&2
      return 1
    fi
    if ! dir_is_writable "$data_root"; then
      _err="$(t_msg "存储目录不可写（请检查目录权限或系统授权）: $data_root" "Storage directory is not writable (check permissions or OS folder authorization): $data_root")"
      [ "$silent" = "1" ] || printf '%s\n' "$_err" >&2
      return 1
    fi
    local marker_file="$data_root/.iptv-storage-marker"
    if [ -n "$expected_marker" ]; then
      if [ ! -f "$marker_file" ]; then
        _err="$(t_msg "未找到存储挂载标记文件 (.iptv-storage-marker)，疑似旧盘未挂载或挂载点为空目录: $data_root。已阻止写入以保护数据。" "Storage mount marker (.iptv-storage-marker) is missing; disk may be unmounted leaving an empty directory: $data_root. Aborting to protect data.")"
        [ "$silent" = "1" ] || printf '%s\n' "$_err" >&2
        return 1
      fi
      local actual_marker
      actual_marker="$(tr -d '[:space:]' < "$marker_file")"
      if [ "$actual_marker" != "$expected_marker" ]; then
        _err="$(t_msg "存储挂载标记不匹配，可能挂错了磁盘或路径被替换: $data_root" "Storage mount marker mismatch; wrong disk or replaced directory detected: $data_root")"
        [ "$silent" = "1" ] || printf '%s\n' "$_err" >&2
        return 1
      fi
    fi
    local key sub_path
    for key in M3U_DATA_PATH RECORDINGS_PATH LIVE_AUDIO_PATH MEDIA_CACHE_PATH MODELS_PATH BACKUP_PATH; do
      sub_path="$(env_get "$envfile" "$key" "")"
      if [ -n "$sub_path" ] && [ ! -d "$sub_path" ]; then
        _err="$(t_msg "已配置的存储子目录丢失（$key=$sub_path），已拒绝自动创建以免落到系统盘。" "Configured storage subdirectory is missing ($key=$sub_path). Refusing to recreate automatically.")"
        [ "$silent" = "1" ] || printf '%s\n' "$_err" >&2
        return 1
      fi
    done
    return 0
  fi

  # Not yet initialized.
  if is_default_data_root; then
    if ! dir_is_writable "$ROOT_DIR"; then
      _err="$(t_msg "安装包目录不可写，无法初始化默认数据目录: $ROOT_DIR" "Bundle directory is not writable; cannot initialize default data dir: $ROOT_DIR")"
      [ "$silent" = "1" ] || printf '%s\n' "$_err" >&2
      return 1
    fi
    return 0
  fi

  # Custom IPTV_DATA_DIR MUST already exist and be writable (never blindly mkdir -p a missing mount point).
  if [ ! -d "$data_root" ]; then
    _err="$(t_msg "指定的自定义存储目录不存在: $data_root。请先挂载磁盘并提前创建/授权该目录，启动器不会自动 mkdir 到系统盘。" "Custom storage directory does not exist: $data_root. Mount the disk and create/authorize the directory first; refusing to mkdir onto the system disk.")"
    [ "$silent" = "1" ] || printf '%s\n' "$_err" >&2
    return 1
  fi
  if ! dir_is_writable "$data_root"; then
    _err="$(t_msg "自定义存储目录不可写（请检查权限或 macOS 文件夹授权）: $data_root" "Custom storage directory is not writable (check permissions or folder authorization): $data_root")"
    [ "$silent" = "1" ] || printf '%s\n' "$_err" >&2
    return 1
  fi
  return 0
}

init_env_if_missing() {
  if [ -e "$envfile" ]; then
    [ -s "$envfile" ] || fail "$(t_msg "$envfile 为空，请先检查。" "$envfile is empty; inspect before continuing.")"
    return 0
  fi
  local password marker_id ffmpeg_bin asr_backend watch_enabled host_arch
  password="$(gen_password)"
  marker_id="$(gen_hex 8)"
  host_arch="$(detect_arch)"
  case "$host_arch" in
    arm64|aarch64) ffmpeg_bin="/usr/bin/ffmpeg" ;;
    *) ffmpeg_bin="auto" ;;
  esac
  if [ "$mode" = "smart" ]; then
    asr_backend="sherpa_sensevoice"
    watch_enabled="1"
  elif [ "$mode" = "demo" ]; then
    asr_backend="mock"
    watch_enabled="1"
  else
    asr_backend="mock"
    watch_enabled="0"
  fi
  (
    set -C
    exec > "$envfile"
    if [ "$mode" = "demo" ]; then
      # Only seed the preference when creating a new Demo configuration.
      if [ "$UI_LANG" = "zh" ]; then
        echo DEMO_LOCALE=zh-CN
      else
        echo DEMO_LOCALE=en
      fi
    fi
    cat <<EOF
COMPOSE_PROFILES=$default_profiles
IPTV_PILOT_IMAGE=$BUNDLE_IMAGE
APP_TAG=$BUNDLE_APP_TAG
IPTV_PILOT_AI_IMAGE=$BUNDLE_IMAGE
IPTV_PILOT_AI_TAG=$BUNDLE_AI_TAG
MONGODB_SERVER_TAG=$BUNDLE_MONGODB_TAG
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
STORAGE_MARKER_ID=$marker_id
STORAGE_INIT=0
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

compose_with_env() {
  local target_env="$1"
  shift
  docker compose -p "$project" --env-file "$target_env" "${files[@]}" "$@"
}

compose() {
  compose_with_env "$envfile" "$@"
}

# Verify a local Docker image matches the expected OS/arch (critical on Apple Silicon).
verify_image_platform() {
  local img_ref="$1" expected="$2"
  [ -n "$expected" ] || return 0
  local actual
  actual="$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$img_ref" 2>/dev/null || printf '')"
  if [ -z "$actual" ]; then
    fail "$(t_msg "无法检查镜像平台（可能未拉取或损坏）: $img_ref" "Could not inspect image platform (missing or unreadable): $img_ref")"
  fi
  actual="$(normalize_platform "$actual")"
  if [ "$actual" != "$expected" ]; then
    fail "$(t_msg "镜像平台不匹配: $img_ref 为 $actual，当前主机要求 $expected。请删除错误架构镜像并重新拉取（不要设置 DOCKER_DEFAULT_PLATFORM=linux/amd64）。" "Image platform mismatch: $img_ref is $actual, but this host requires $expected. Remove the mismatched image and re-pull (do not force DOCKER_DEFAULT_PLATFORM=linux/amd64).")"
  fi
}

verify_active_images_platform() {
  local target_env="$1"
  local expected
  expected="$(expected_docker_platform)"
  [ -n "$expected" ] || return 0
  local img_repo app_tag ai_repo ai_tag mongo_tag profs
  img_repo="$(env_get "$target_env" IPTV_PILOT_IMAGE "$BUNDLE_IMAGE")"
  app_tag="$(env_get "$target_env" APP_TAG "$BUNDLE_APP_TAG")"
  ai_repo="$(env_get "$target_env" IPTV_PILOT_AI_IMAGE "$BUNDLE_IMAGE")"
  ai_tag="$(env_get "$target_env" IPTV_PILOT_AI_TAG "$BUNDLE_AI_TAG")"
  mongo_tag="$(env_get "$target_env" MONGODB_SERVER_TAG "$BUNDLE_MONGODB_TAG")"
  profs="$(env_get "$target_env" COMPOSE_PROFILES "$default_profiles")"
  verify_image_platform "mongodb/mongodb-community-server:${mongo_tag}" "$expected"
  verify_image_platform "${img_repo}:${app_tag}" "$expected"
  if [ "$mode" != "demo" ] && has_profile "$profs" "ai"; then
    verify_image_platform "${ai_repo}:${ai_tag}" "$expected"
  fi
}

# Stop asr explicitly and never swallow errors when leaving smart mode.
stop_asr_if_present() {
  local asr_ids still_running
  if ! asr_ids="$(compose --profile ai ps -q asr)"; then
    fail "$(t_msg "查询 asr 容器状态失败，无法确认已停止。" "Failed to inspect asr container status; cannot confirm it is stopped.")"
  fi
  if [ -n "$asr_ids" ]; then
    if ! compose --profile ai stop asr; then
      fail "$(t_msg "停止 asr 容器失败，请检查 Docker 状态后重试。" "Failed to stop asr container; check Docker status and retry.")"
    fi
  fi
  if ! still_running="$(compose --profile ai ps -q --status running asr)"; then
    fail "$(t_msg "复核 asr 运行状态失败。" "Failed to verify that asr is stopped.")"
  fi
  if [ -n "$still_running" ]; then
    fail "$(t_msg "asr 容器仍在运行，操作中止。" "asr container is still running; aborting.")"
  fi
}

# Check active/queued/imminent recordings via MongoDB fallback when Web API is unavailable.
check_recordings_via_mongo() {
  local target_env="$1" mongo_id counts r q im
  mongo_id="$(compose_with_env "$target_env" ps -q --status running mongodb 2>/dev/null)" || return 2
  [ -n "$mongo_id" ] || return 2
  local database uri
  uri="$(env_get "$target_env" MONGODB_URI)"
  case "$uri" in
    mongodb://*@mongodb:27017/*|mongodb://mongodb:27017/*) ;;
    *) return 2 ;;
  esac
  database="$(env_get "$target_env" MONGODB_DATABASE iptv_pilot)"
  case "$database" in *[!a-zA-Z0-9_-]*|'') return 2 ;; esac
  # Query the local replica set directly. The server has no application URI.
  # Validate the stream before command substitution strips trailing newlines.
  counts="$(compose_with_env "$target_env" exec -T mongodb mongosh --quiet --norc "$database" --eval '
    if (!db.hello().isWritablePrimary || !db.getCollectionNames().includes("recordings")) quit(2);
    const n = new Date(), soon = new Date(n.getTime()+300000);
    const queued = {status:"queued", capture_mode:{$ne:"catchup"}};
    print([
      db.recordings.countDocuments({status:"recording"}),
      db.recordings.countDocuments({...queued, scheduled_start:{$lte:n}}),
      db.recordings.countDocuments({...queued, scheduled_start:{$lte:soon}, scheduled_end:{$gte:n}})
    ].join(" "));
  ' 2>/dev/null | awk '
    /^[0-9]+ [0-9]+ [0-9]+$/ { valid++; print }
    END { if (NR != 1 || valid != 1) exit 1 }
  ')" || return 2
  read -r r q im <<< "$counts"
  if [ "$counts" != "0 0 0" ]; then
    fail "$(t_msg "检测到在途或即将开始的录制（录制中=$r, 已到点排队=$q, 5分钟内=$im），已阻止升级/回退。请等待录制结束后重试。" "Active or imminent recordings detected (running=$r, queued=$q, imminent=$im); upgrade/rollback blocked. Wait until recordings finish and retry.")"
  fi
  return 0
}

# Block upgrade & rollback whenever recordings are running, queued, or imminent.
guard_no_active_recordings() {
  local target_env="$1"
  [ -f "$target_env" ] || return 0
  local web_id rec_id
  if ! web_id="$(compose_with_env "$target_env" ps -q --status running web)"; then
    fail "$(t_msg "无法查询 web 容器状态，为保护在途录制已中止升级/回退。" "Failed to inspect web container state; aborting upgrade/rollback to protect active recordings.")"
  fi
  if ! rec_id="$(compose_with_env "$target_env" ps -q --status running recorder)"; then
    fail "$(t_msg "无法查询 recorder 容器状态，为保护在途录制已中止升级/回退。" "Failed to inspect recorder container state; aborting upgrade/rollback to protect active recordings.")"
  fi
  if [ -z "$web_id" ] && [ -z "$rec_id" ]; then
    return 0
  fi

  if [ -n "$web_id" ]; then
    local local_port web_token body parsed r q im
    local_port="$(env_get "$target_env" WEB_PORT "$default_port")"
    web_token="$(env_get "$target_env" WEB_API_TOKEN "")"
    if [ -n "$web_token" ]; then
      body="$(printf 'Authorization: Bearer %s\n' "$web_token" | curl --noproxy '*' --fail --silent --show-error -H @- "http://127.0.0.1:${local_port}/api/system/status" 2>/dev/null)" || body=""
    else
      body="$(curl --noproxy '*' --fail --silent --show-error "http://127.0.0.1:${local_port}/api/system/status" 2>/dev/null)" || body=""
    fi
    if [ -n "$body" ]; then
      parsed="$(printf '%s' "$body" | awk '
        function get_num(text, key,    pat, s) {
          pat = "\"" key "\"[ \t]*:[ \t]*[0-9]+[ \t]*[,}]"
          if (match(text, pat)) {
            s = substr(text, RSTART, RLENGTH)
            sub(/^[^:]*:[ \t]*/, "", s)
            sub(/[ \t]*[,}]$/, "", s)
            return s
          }
          return ""
        }
        { buf = buf " " $0 }
        END {
          r = get_num(buf, "recordings_running")
          q = get_num(buf, "recordings_queued")
          im = get_num(buf, "recordings_imminent")
          if (r != "" && q != "" && im != "") {
            print r " " q " " im
          }
        }
      ')"
      if [ -n "$parsed" ]; then
        read -r r q im <<< "$parsed"
        if [ "$parsed" != "0 0 0" ]; then
          fail "$(t_msg "检测到在途或即将开始的录制（录制中=$r, 已到点排队=$q, 5分钟内=$im），已阻止升级/回退。请等待录制结束后重试。" "Active or imminent recordings detected (running=$r, queued=$q, imminent=$im); upgrade/rollback blocked. Wait until recordings finish and retry.")"
        fi
        return 0
      fi
    fi
  fi

  # Fallback to MongoDB when Web API is unreachable or stopped while recorder runs.
  if check_recordings_via_mongo "$target_env"; then
    return 0
  fi
  fail "$(t_msg "服务正在运行但无法确认是否有在途录制，为避免中断录像已阻止升级/回退。" "Containers are running but active recording status could not be confirmed; blocking upgrade/rollback for safety.")"
}

guard_downgrade_compatibility() {
  local current_env="$1" target_app_tag="$2" target_mongo_tag="$3" snap_id="${4:-}"
  [ -f "$current_env" ] || return 0
  local cur_app cur_mongo
  cur_app="$(env_get "$current_env" APP_TAG "$BUNDLE_APP_TAG")"
  cur_mongo="$(env_get "$current_env" MONGODB_SERVER_TAG "$BUNDLE_MONGODB_TAG")"

  if [ -n "$target_mongo_tag" ] && [ -n "$cur_mongo" ] && [ "$cur_mongo" != "$target_mongo_tag" ]; then
    if [ "$confirm_db_downgrade" != "true" ]; then
      fail "$(t_msg "数据库镜像标签发生变化（$cur_mongo -> $target_mongo_tag），MongoDB 数据文件兼容性/FCV 未知。已阻止无提示变更/降级，请先备份并在确认兼容后显式传入 --confirm-db-downgrade。" "MongoDB image tag differs ($cur_mongo -> $target_mongo_tag); on-disk compatibility/FCV is unknown. Refusing silent change/downgrade. Back up first and pass --confirm-db-downgrade only after verifying compatibility.")"
    fi
  fi

  if [ -n "$target_app_tag" ] && [ -n "$cur_app" ] && semver_gt "$cur_app" "$target_app_tag"; then
    if [ "$confirm_downgrade" != "true" ]; then
      local archive_note=""
      if [ -n "$snap_id" ] && [ -f "$history_dir/$snap_id/backup.meta" ]; then
        local b_status b_arch
        b_status="$(env_get "$history_dir/$snap_id/backup.meta" BACKUP_STATUS "none")"
        b_arch="$(env_get "$history_dir/$snap_id/backup.meta" BACKUP_ARCHIVE "")"
        if [ "$b_status" = "attached" ] && [ -n "$b_arch" ]; then
          archive_note="$(t_msg "（该快照绑定归档: $b_arch）" " (bound archive: $b_arch)")"
        else
          archive_note="$(t_msg "（该快照无绑定数据库归档）" " (no database archive bound to this snapshot)")"
        fi
      fi
      fail "$(t_msg "检测到应用版本降级（$cur_app -> $target_app_tag），数据库结构兼容性未知${archive_note}。已阻止无提示降级，请确认后再显式传入 --confirm-downgrade。" "Application downgrade detected ($cur_app -> $target_app_tag); database schema compatibility is unknown${archive_note}. Refusing silent downgrade. Re-run with --confirm-downgrade only after verifying compatibility.")"
    fi
  fi
}

# POSIX awk log & text scrubber: removes ALL URLs, inline secrets, emails, private IPs, and host paths.
scrub_log_lines() {
  awk '
    function replace_ci(line, pat, repl,    out, rest, low, s, e, prefix) {
      out = ""
      rest = line
      while (1) {
        low = tolower(rest)
        if (!match(low, pat)) break
        prefix = substr(rest, 1, RSTART - 1)
        out = out prefix repl
        rest = substr(rest, RSTART + RLENGTH)
      }
      return out rest
    }
    function scrub_kv(line,    out, rest, low, mstart, mlen, prefix, hit, eq, key) {
      out = ""
      rest = line
      while (1) {
        low = tolower(rest)
        if (!match(low, /(password|passwd|pwd|token|secret|api_key|apikey|api-key|auth|authorization|cookie|smtp_[a-z0-9_]*|accountinfo|sig|signature|m3u_[a-z0-9_]*|epg_[a-z0-9_]*|stream_[a-z0-9_]*|source_[a-z0-9_]*|proxy)[ \t]*[=:][ \t]*("[^"]*"|'\''[^'\'']*'\''|[^ \t,;)"'\'']+)/)) break
        mstart = RSTART
        mlen = RLENGTH
        prefix = substr(rest, 1, mstart - 1)
        hit = substr(rest, mstart, mlen)
        eq = match(hit, /[ \t]*[=:]/)
        key = substr(hit, 1, eq - 1)
        out = out prefix key "=[REDACTED]"
        rest = substr(rest, mstart + mlen)
      }
      return out rest
    }
    function scrub_ipv4(line,    out, rest, prefix, ip) {
      out = ""
      rest = line
      while (match(rest, /[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+/)) {
        prefix = substr(rest, 1, RSTART - 1)
        ip = substr(rest, RSTART, RLENGTH)
        if (ip == "127.0.0.1" || ip == "0.0.0.0") {
          out = out prefix ip
        } else {
          out = out prefix "[IP_REDACTED]"
        }
        rest = substr(rest, RSTART + RLENGTH)
      }
      return out rest
    }
    {
      line = $0
      # Strip ALL URLs completely (scheme, user:pass, hostname, port, path, query)
      line = replace_ci(line, "(https?|rtsp|rtmp|rtp|udp|mms|mongodb([+]srv)?|redis|amqp|socks5h?)://[^][ \t\"'\''<>(){},;]+", "[URL_REDACTED]")
      # Scrub Bearer tokens
      line = replace_ci(line, "bearer[ \t]+[^ \t,;)\"'\'']+", "Bearer [REDACTED]")
      # Scrub KEY=VALUE / KEY: VALUE anywhere on line (including after "web | " prefix)
      line = scrub_kv(line)
      # Scrub emails
      line = replace_ci(line, "[a-z0-9._%+-]+@[a-z0-9.-]+[.][a-z][a-z]+", "[EMAIL_REDACTED]")
      # Scrub non-loopback IPv4 addresses
      line = scrub_ipv4(line)
      # Scrub Windows drive paths before POSIX mount paths so C:/Users/... becomes [PATH_REDACTED]
      line = replace_ci(line, "[a-z]:/[^][ \t\"'\''<>(){},;]+", "[PATH_REDACTED]")
      line = replace_ci(line, "(/users|/home|/volumes|/mnt|/media|/nas)/[^][ \t\"'\''<>(){},;]+", "[PATH_REDACTED]")
      print line
    }
  '
}

snapshot_state() {
  local tag="${1:-snapshot}"
  local timestamp stamp snap_dir sequence=0
  timestamp="$(date -u +%Y%m%dT%H%M%SZ)" || return 1
  mkdir -p "$history_dir" || return 1
  # Reserve a fresh directory even when several attempts share one second.
  while :; do
    printf -v stamp '%s-%06d-%s' "$timestamp" "$sequence" "$tag"
    snap_dir="$history_dir/$stamp"
    if mkdir "$snap_dir" 2>/dev/null; then break; fi
    if [ ! -d "$snap_dir" ] || [ "$sequence" -ge 999999 ]; then
      printf 'Cannot create snapshot directory: %s\n' "$snap_dir" >&2
      return 1
    fi
    sequence=$((sequence + 1))
  done
  if [ -f "$envfile" ]; then
    cp "$envfile" "$snap_dir/env.local" || return 1
    chmod 600 "$snap_dir/env.local" 2>/dev/null || true
    cat > "$snap_dir/snapshot.meta" <<EOF
APP_TAG=$(env_get "$envfile" APP_TAG "$BUNDLE_APP_TAG")
IPTV_PILOT_AI_TAG=$(env_get "$envfile" IPTV_PILOT_AI_TAG "$BUNDLE_AI_TAG")
MONGODB_SERVER_TAG=$(env_get "$envfile" MONGODB_SERVER_TAG "$BUNDLE_MONGODB_TAG")
COMPOSE_PROFILES=$(env_get "$envfile" COMPOSE_PROFILES "$default_profiles")
CREATED_AT=$(date -u +%Y-%m-%dT%H:%M:%SZ)
EOF
    chmod 600 "$snap_dir/snapshot.meta" 2>/dev/null || true
  fi
  if [ -f "$MANIFEST_FILE" ]; then
    cp "$MANIFEST_FILE" "$snap_dir/manifest.json"
  fi
  cat > "$snap_dir/backup.meta" <<EOF
BACKUP_STATUS=none
BACKUP_ARCHIVE=
BACKUP_SHA256=
BACKUP_CREATED_AT=
EOF
  chmod 600 "$snap_dir/backup.meta" 2>/dev/null || true
  printf '%s\n' "$stamp" > "$history_dir/latest"
  printf '%s' "$stamp"
}

write_backup_meta() {
  local snap_dir="$1" status="$2" archive="${3:-}" digest="${4:-}" created="${5:-}"
  cat > "$snap_dir/backup.meta" <<EOF
BACKUP_STATUS=$status
BACKUP_ARCHIVE=$archive
BACKUP_SHA256=$digest
BACKUP_CREATED_AT=$created
EOF
  chmod 600 "$snap_dir/backup.meta" 2>/dev/null || true
}

run_backup_for_snapshot() {
  local snap_dir="$1" output archive_path archive_name backup_dir host_archive digest
  # The Linux backup bind mount is private to the launcher (umask 077).
  local -a backup_args=(--profile maintenance run --rm)
  if [ "$(detect_os)" = linux ] && [ "$EUID" -ne 0 ]; then
    backup_args+=(--user "$EUID:$(id -g)")
  fi
  output="$(compose "${backup_args[@]}" backup 2>&1)" || {
    printf '%s\n' "$output" >&2
    fail "$(t_msg "数据库备份失败，已中止操作。" "Database backup failed; aborting.")"
  }
  printf '%s\n' "$output"
  archive_path="$(printf '%s\n' "$output" | awk '
    index($0, "backup complete: ") {
      p = $0
      sub(/^.*backup complete: /, "", p)
      sub(/\r$/, "", p)
      found = p
    }
    END { print found }
  ')"
  [ -n "$archive_path" ] || fail "$(t_msg "备份完成但未能解析归档文件名，拒绝写入不可靠的快照绑定。" "Backup finished but archive filename could not be parsed; refusing unreliable snapshot binding.")"
  archive_name="$(basename "$archive_path")"
  case "$archive_name" in
    ""|"."|".."|*/*) fail "$(t_msg "解析到的归档文件名不安全: $archive_name" "Parsed archive filename is unsafe: $archive_name")" ;;
  esac
  backup_dir="$(env_get "$envfile" BACKUP_PATH "$data_root/backup")"
  host_archive="$backup_dir/$archive_name"
  [ -f "$host_archive" ] || fail "$(t_msg "备份输出归档在宿主机目录中未找到: $host_archive" "Reported backup archive was not found on host: $host_archive")"
  digest="$(sha256_file "$host_archive")"
  write_backup_meta "$snap_dir" "attached" "$archive_name" "$digest" "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
}

print_troubleshooting_guide() {
  if [ "$UI_LANG" = "zh" ]; then
    cat <<'EOF'
常见故障与排查建议:
  - Docker CLI / daemon 不可用: Linux 安装并启动 docker 服务；macOS 启动 Docker Desktop 后重试。
  - Compose 版本过低 (< 2.24.4): 升级 Docker Desktop 或 docker-compose-plugin（需支持 !override / !reset）。
  - x86-64 报缺 AVX: MongoDB 8.2 需要 CPU 暴露 AVX 指令集；请在宿主机 BIOS/虚拟机中开启直通 CPU。
  - Apple Silicon 架构不匹配: 确认 Docker 引擎为 linux/arm64，清除误拉取的 linux/amd64 镜像，不要设置 DOCKER_DEFAULT_PLATFORM=linux/amd64。
  - 存储目录不存在 / 挂载丢失: 检查外置盘是否挂载以及 .iptv-storage-marker 是否完好；不要让启动器自动 mkdir 落到系统盘。
  - 端口冲突: 调整 .env.portable.local 中的 WEB_PORT（默认 5190，Demo 5191），或先停用占用进程。
  - 2 核 / 4 GiB 试验档: 仅建议运行 lite 单路录制与回看；smart/AI 需显式加 --allow-low-spec。
  - 拉取镜像或下载模型失败: enable-smart / upgrade 不会改写正式配置，请检查网络/代理后重试。
  - 在途录制阻止升级/回退: 等待正在录制或 5 分钟内即将开始的预约结束后再执行 upgrade / rollback。
  - 未知数据库兼容性阻止降级: 先确认版本兼容与绑定归档，再决定是否传入 --confirm-downgrade / --confirm-db-downgrade。
EOF
  else
    cat <<'EOF'
Common Issues & Remediation:
  - Docker CLI / daemon unreachable: Start Docker Engine (Linux) or Docker Desktop (macOS), then retry.
  - Compose older than 2.24.4: Upgrade Docker Desktop or docker-compose-plugin (!override / !reset required).
  - x86-64 missing AVX: MongoDB 8.2 requires AVX; enable host-passthrough CPU flags in your VM/hypervisor.
  - Apple Silicon arch mismatch: Ensure Docker engine and images are linux/arm64; unset DOCKER_DEFAULT_PLATFORM=linux/amd64.
  - Missing storage dir / detached mount: Check disk mount, permissions/OS folder authorization, and .iptv-storage-marker; do not mkdir onto the system disk.
  - Port conflict: Update WEB_PORT in .env.portable.local (5190 default, 5191 Demo) or stop the conflicting listener.
  - 2 vCPU / 4 GiB experimental tier: Supported for lite single-channel only; smart/AI requires explicit --allow-low-spec.
  - Pull or model download failure: enable-smart and upgrade preserve live env on failure; check network/proxy and retry.
  - Active recordings blocking upgrade/rollback: Wait until running/queued/imminent captures finish before retrying.
  - Unknown DB downgrade compatibility: Verify compatibility and snapshot-bound archive before passing --confirm-downgrade / --confirm-db-downgrade.
EOF
  fi
}

run_preflight() {
  local check_mode="$mode"
  local failed=0
  local warned=0

  pf_pass() { printf '[PASS] %s\n' "$*"; }
  pf_warn() { warned=1; printf '[WARN] %s\n' "$*"; }
  pf_fail() { failed=1; printf '[FAIL] %s\n' "$*" >&2; }
  pf_hint() { printf '[%s] %s\n' "$(t_msg "建议" "HINT")" "$*" >&2; }

  # 1. Docker CLI, daemon & Compose version
  if command -v docker >/dev/null 2>&1; then
    pf_pass "$(t_msg "已找到 Docker CLI" "Docker CLI found")"
  else
    pf_fail "$(t_msg "未找到 Docker CLI。请先安装 Docker Engine (Linux) 或 Docker Desktop (macOS)。" "Docker CLI not found. Install Docker Engine (Linux) or Docker Desktop (macOS).")"
    pf_hint "$(t_msg "安装完成后确认 docker --version 可正常执行。" "Verify docker --version works after installation.")"
    return 1
  fi

  if docker info >/dev/null 2>&1; then
    pf_pass "$(t_msg "Docker daemon 可达" "Docker daemon is reachable")"
  else
    pf_fail "$(t_msg "Docker daemon 未运行或不可达。" "Docker daemon is not running or unreachable.")"
    pf_hint "$(t_msg "启动 Docker 服务 / Docker Desktop 后重新运行 preflight。" "Start Docker Engine / Docker Desktop and re-run preflight.")"
    return 1
  fi

  local compose_ver
  compose_ver=$(docker compose version --short 2>/dev/null | awk 'NR==1 { gsub(/[[:space:]]/, ""); v=$0 } END { print v }' || true)
  if [ -z "$compose_ver" ]; then
    pf_fail "$(t_msg "未检测到 Docker Compose v2 插件（要求 >= $MIN_COMPOSE_VERSION）。" "Docker Compose v2 plugin not available (need >= $MIN_COMPOSE_VERSION).")"
  elif semver_ge "$compose_ver" "$MIN_COMPOSE_VERSION"; then
    pf_pass "$(t_msg "Docker Compose 版本 $compose_ver (>= $MIN_COMPOSE_VERSION)" "Docker Compose version $compose_ver (>= $MIN_COMPOSE_VERSION)")"
  else
    pf_fail "$(t_msg "Docker Compose 版本 $compose_ver 低于要求 $MIN_COMPOSE_VERSION（需要支持 !override / !reset）。" "Docker Compose version $compose_ver is older than required $MIN_COMPOSE_VERSION (needed for !override / !reset).")"
  fi

  # 2. OS & CPU architecture + 3. MongoDB 8.2 ISA check (single awk pass, zero SIGPIPE)
  local os arch
  os="$(detect_os)"
  arch="$(detect_arch)"
  case "${os}/${arch}" in
    linux/x86_64|linux/amd64)
      pf_pass "$(t_msg "主机平台 linux/amd64（第一批）" "Host platform linux/amd64 (Tier 1)")"
      local cpuinfo="${IPTV_PORTABLE_CPUINFO_FILE:-/proc/cpuinfo}"
      if [ -r "$cpuinfo" ]; then
        if cpuinfo_has_avx "$cpuinfo"; then
          pf_pass "$(t_msg "CPU 暴露 AVX 指令集（兼容 MongoDB 8.2）" "CPU exposes AVX (compatible with MongoDB 8.2)")"
        else
          pf_fail "$(t_msg "CPU 未暴露 AVX 指令集，不满足 MongoDB 8.2 on x86-64 要求。" "CPU does not expose AVX flag required by MongoDB 8.2 on x86-64.")"
          pf_hint "$(t_msg "如在虚拟机中运行，请开启 CPU 直通 (host-passthrough)。" "In a VM, enable host-passthrough CPU mode to expose AVX.")"
        fi
      else
        pf_warn "$(t_msg "无法读取 $cpuinfo 以校验 AVX 指令集。" "Could not read $cpuinfo to verify AVX instruction set.")"
      fi
      ;;
    darwin/arm64|darwin/aarch64)
      pf_pass "$(t_msg "主机平台 darwin/arm64（Apple Silicon，第一批）" "Host platform darwin/arm64 (Apple Silicon, Tier 1)")"
      if [ "$arm64_env_override_warn" = "1" ]; then
        pf_warn "$(t_msg "检测到 shell 中设置了 DOCKER_DEFAULT_PLATFORM=$orig_docker_default_platform，已自动强制覆盖为 linux/arm64。" "Shell had DOCKER_DEFAULT_PLATFORM=$orig_docker_default_platform; overridden to linux/arm64.")"
      fi
      local docker_plat
      docker_plat=$(normalize_platform "$(docker info --format '{{.OSType}}/{{.Architecture}}' 2>/dev/null || printf '')")
      case "$docker_plat" in
        linux/arm64) pf_pass "$(t_msg "Docker 引擎架构为 linux/arm64" "Docker engine reports linux/arm64")" ;;
        "") pf_warn "$(t_msg "无法读取 Docker 引擎架构。" "Could not read Docker engine architecture.")" ;;
        *)
          pf_fail "$(t_msg "Apple Silicon 需要 linux/arm64 Docker 引擎，实际为 $docker_plat。" "Expected linux/arm64 Docker engine on Apple Silicon, got $docker_plat.")"
          pf_hint "$(t_msg "请切换到本机 Apple Silicon Docker Desktop 并避免 Rosetta/amd64 模拟。" "Switch to native Apple Silicon Docker Desktop (linux/arm64).")"
          ;;
      esac
      ;;
    linux/arm64|linux/aarch64)
      pf_warn "$(t_msg "主机平台 linux/arm64 属于第二批（尚未完成实机验收）。" "Host platform linux/arm64 is Batch 2 (not yet verified on real hardware).")"
      ;;
    *)
      pf_fail "$(t_msg "不支持的平台 ${os}/${arch}（第一批面向 Linux x86-64 与 Apple Silicon macOS）。" "Unsupported platform ${os}/${arch}. Tier 1 targets Linux x86-64 and Apple Silicon macOS.")"
      ;;
  esac

  # Check locally present image platforms without failing when not pulled yet.
  local expected_plat
  expected_plat="$(expected_docker_platform)"
  if [ -n "$expected_plat" ]; then
    local chk_img chk_app_tag chk_mongo_tag chk_ai_img chk_ai_tag chk_profs ref inspected
    chk_img="$(env_get "$envfile" IPTV_PILOT_IMAGE "$BUNDLE_IMAGE")"
    chk_app_tag="$(env_get "$envfile" APP_TAG "$BUNDLE_APP_TAG")"
    chk_ai_img="$(env_get "$envfile" IPTV_PILOT_AI_IMAGE "$BUNDLE_IMAGE")"
    chk_ai_tag="$(env_get "$envfile" IPTV_PILOT_AI_TAG "$BUNDLE_AI_TAG")"
    chk_mongo_tag="$(env_get "$envfile" MONGODB_SERVER_TAG "$BUNDLE_MONGODB_TAG")"
    chk_profs="$(env_get "$envfile" COMPOSE_PROFILES "$default_profiles")"
    for ref in "${chk_img}:${chk_app_tag}" "mongodb/mongodb-community-server:${chk_mongo_tag}"; do
      inspected="$(normalize_platform "$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$ref" 2>/dev/null || printf '')")"
      if [ -n "$inspected" ] && [ "$inspected" != "$expected_plat" ]; then
        pf_fail "$(t_msg "本地镜像平台不匹配: $ref 为 $inspected，要求 $expected_plat。" "Local image platform mismatch: $ref is $inspected, expected $expected_plat.")"
        pf_hint "$(t_msg "删除错误架构镜像后重新拉取 $expected_plat 版本。" "Remove the mismatched image and re-pull the $expected_plat manifest.")"
      elif [ -n "$inspected" ]; then
        pf_pass "$(t_msg "本地镜像平台匹配 ($inspected): $ref" "Local image platform matches ($inspected): $ref")"
      fi
    done
    if [ "$check_mode" = "smart" ] || { [ "$check_mode" != "demo" ] && has_profile "$chk_profs" "ai"; }; then
      ref="${chk_ai_img}:${chk_ai_tag}"
      inspected="$(normalize_platform "$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$ref" 2>/dev/null || printf '')")"
      if [ -n "$inspected" ] && [ "$inspected" != "$expected_plat" ]; then
        pf_fail "$(t_msg "本地 AI 镜像平台不匹配: $ref 为 $inspected，要求 $expected_plat。" "Local AI image platform mismatch: $ref is $inspected, expected $expected_plat.")"
      fi
    fi
  fi

  # 4. Storage path, mount marker & write permissions (NEVER blindly mkdir missing mount points!)
  local storage_target="$data_root"
  if [ "$check_mode" = "demo" ]; then
    storage_target="$ROOT_DIR"
  fi
  if validate_storage_path 1; then
    if [ "$check_mode" != "demo" ] && is_default_data_root && [ ! -d "$data_root" ]; then
      pf_pass "$(t_msg "默认数据根目录可初始化（未提前创建）: $ROOT_DIR" "Bundle root is writable for default data init: $ROOT_DIR")"
    else
      pf_pass "$(t_msg "存储路径已验证且可写: $storage_target" "Storage path verified and writable: $storage_target")"
    fi
  else
    local storage_err
    storage_err="$(validate_storage_path 0 2>&1 || true)"
    pf_fail "$storage_err"
    pf_hint "$(t_msg "确认外置盘已挂载、目录权限与 macOS/Linux 文件夹授权正常后再重试。" "Verify disk mount, permissions, and OS folder authorization before retrying.")"
  fi

  # 5. Demo compact profile check
  if [ "$check_mode" = "demo" ] && [ -f "$envfile" ]; then
    local demo_profs
    demo_profs="$(env_get "$envfile" COMPOSE_PROFILES "")"
    if has_profile "$demo_profs" "compact"; then
      pf_pass "$(t_msg "Demo 配置已启用 compact（包含 background 调度）" "Demo env includes compact profile (background scheduler enabled)")"
    else
      pf_fail "$(t_msg "Demo 配置缺少 compact profile，background 不会启动。" "Demo env is missing compact profile; background scheduler will not run.")"
    fi
  fi

  # 6. Port availability (loopback WEB_PORT)
  local web_port
  web_port="$(env_get "$envfile" WEB_PORT "$default_port")"
  if check_port_in_use "$web_port"; then
    local owned=""
    if [ -f "$envfile" ]; then
      owned=$(compose port web 8080 2>/dev/null || true)
    fi
    if [ -n "$owned" ]; then
      pf_pass "$(t_msg "回环端口 $web_port 已由当前项目绑定 ($owned)" "Loopback port $web_port is already bound by this project ($owned)")"
    else
      pf_fail "$(t_msg "回环端口 127.0.0.1:$web_port 已被占用。" "Port 127.0.0.1:$web_port is already in use.")"
      pf_hint "$(t_msg "修改 $envfile 中的 WEB_PORT 或停止占用进程。" "Change WEB_PORT in $envfile or stop the conflicting process.")"
    fi
  else
    pf_pass "$(t_msg "回环端口 127.0.0.1:$web_port 可用" "Loopback port 127.0.0.1:$web_port is available")"
  fi

  # 7. Disk free space
  local min_disk=10
  if [ "$check_mode" = "demo" ]; then min_disk=2; fi
  if [ "$check_mode" = "smart" ]; then min_disk=15; fi
  local free_gib
  free_gib="$(detect_free_disk_gib "$storage_target")"
  if [ -n "$free_gib" ] && [ "$free_gib" -ge 0 ] 2>/dev/null; then
    if [ "$free_gib" -lt "$min_disk" ]; then
      pf_fail "$(t_msg "磁盘可用空间 ${free_gib} GiB 低于 '$check_mode' 模式要求 (${min_disk} GiB)。" "Free disk space ${free_gib} GiB is below required ${min_disk} GiB for mode '$check_mode'.")"
    else
      pf_pass "$(t_msg "磁盘可用空间 ${free_gib} GiB (>= ${min_disk} GiB，模式 '$check_mode')" "Free disk space ${free_gib} GiB (>= ${min_disk} GiB for mode '$check_mode')")"
    fi
  else
    pf_warn "$(t_msg "无法检测 $storage_target 的磁盘可用空间。" "Could not determine free disk space for $storage_target.")"
  fi

  # 8. CPU & RAM experimental 2C/4GiB advisory
  local cores mem_mib
  cores="$(detect_cpu_cores)"
  mem_mib="$(detect_mem_mib)"
  if [ "${cores:-0}" -gt 0 ] 2>/dev/null && [ "${mem_mib:-0}" -gt 0 ] 2>/dev/null; then
    if [ "$cores" -le 2 ] || [ "$mem_mib" -le 4096 ]; then
      pf_warn "$(t_msg "检测到低配主机（${cores} 核 / ${mem_mib} MiB 内存）：2C/4GiB 仅试验档（仅建议 lite 单路）。" "Low-spec host detected (${cores} vCPU / ${mem_mib} MiB RAM): 2C/4GiB is EXPERIMENTAL (Lite single-channel only).")"
      if [ "$check_mode" = "smart" ] && [ "$allow_low_spec" != "true" ]; then
        pf_fail "$(t_msg "2C/4GiB 主机默认拦截 smart/AI 模式；确认风险后须显式传入 --allow-low-spec。" "Smart/AI mode is blocked on 2C/4GiB hosts unless --allow-low-spec is explicitly passed.")"
      fi
    else
      pf_pass "$(t_msg "主机资源 ${cores} 核 / ${mem_mib} MiB 内存" "Host resources ${cores} vCPU / ${mem_mib} MiB RAM")"
    fi
  else
    pf_warn "$(t_msg "无法检测主机 CPU/内存容量。" "Could not detect host CPU/RAM capacity.")"
  fi

  if [ "$failed" -ne 0 ]; then
    return 1
  fi
  if [ "$warned" -ne 0 ]; then
    info "$(t_msg "预检完成（存在警告）。" "Preflight completed with warnings.")"
  else
    info "$(t_msg "预检通过。" "Preflight passed.")"
  fi
  return 0
}

# A mode change or rollback must never relocate storage or initialize a mount.
check_transition_storage() {
  local envfile="$1"
  awk -v root="$data_root" '
    BEGIN {
      paths["IPTV_DATA_DIR"]=root
      paths["M3U_DATA_PATH"]=root "/m3u"
      paths["RECORDINGS_PATH"]=root "/recordings"
      paths["LIVE_AUDIO_PATH"]=root "/live-audio"
      paths["MEDIA_CACHE_PATH"]=root "/media-cache"
      paths["MODELS_PATH"]=root "/models"
      paths["BACKUP_PATH"]=root "/backup"
      paths["STORAGE_INIT"]="1"
    }
    {
      key=substr($0,1,index($0,"=")-1)
      if (key in paths) {
        if ($0 != key "=" paths[key]) invalid=1
        seen[key]++
      }
    }
    END { for (key in paths) if (invalid || seen[key]!=1) exit 1 }
  ' "$envfile" && [ -n "$(env_get "$envfile" STORAGE_MARKER_ID)" ] &&
    validate_storage_path || fail "$(t_msg "存储路径或挂载标记无效。" "Invalid storage paths or mount marker.")"
}

activate_staged_env() {
  local previous port
  check_transition_storage "$envfile"
  check_transition_storage "$staged_env"
  compose_with_env "$staged_env" config --quiet
  verify_active_images_platform "$staged_env"
  guard_no_active_recordings "$envfile"
  if [ -n "${1:-}" ]; then
    snap="$(snapshot_state "$1")"
  fi
  previous="$history_dir/$snap/env.local"
  if ! has_profile "$(env_get "$staged_env" COMPOSE_PROFILES)" ai; then
    stop_asr_if_present
  fi
  mv "$staged_env" "$envfile"
  trap - EXIT
  port="$(env_get "$envfile" WEB_PORT "$default_port")"
  if ! compose up -d --no-build --wait --wait-timeout 180 || ! health_check "$port"; then
    cp "$previous" "$staged_env"
    mv "$staged_env" "$envfile"
    check_transition_storage "$envfile"
    if ! has_profile "$(env_get "$previous" COMPOSE_PROFILES)" ai; then
      stop_asr_if_present
    fi
    if ! compose up -d --no-build --wait --wait-timeout 180; then
      fail "$(t_msg "已恢复配置，服务恢复失败，请检查快照 $snap。" "Config restored but service recovery failed. Inspect snapshot $snap.")"
    fi
    fail "$(t_msg "启动或健康检查失败，已恢复配置 $snap。" "Startup or health check failed. Previous config restored from $snap.")"
  fi
}

ensure_data_dirs() {
  [ "$mode" = "demo" ] && return 0
  validate_storage_path 0 || fail "$(t_msg "存储路径校验失败，已中止创建目录。" "Storage path validation failed; aborting directory setup.")"
  if [ -f "$envfile" ] && [ "$(env_get "$envfile" STORAGE_INIT "0")" = "1" ]; then
    return 0
  fi
  mkdir -p "$data_root/m3u/epg" "$data_root/recordings" "$data_root/live-audio" "$data_root/media-cache" "$data_root/models" "$data_root/backup" "$data_root/diagnostics"
  if [ ! -e "$data_root/m3u/epg/epg.xml" ]; then
    printf '%s\n' '<tv></tv>' > "$data_root/m3u/epg/epg.xml"
  fi
  if [ -f "$envfile" ]; then
    local marker_id
    marker_id="$(env_get "$envfile" STORAGE_MARKER_ID "")"
    if [ -z "$marker_id" ]; then
      marker_id="$(gen_hex 8)"
      env_set "$envfile" STORAGE_MARKER_ID "$marker_id"
    fi
    printf '%s\n' "$marker_id" > "$data_root/.iptv-storage-marker"
    chmod 600 "$data_root/.iptv-storage-marker" 2>/dev/null || true
    env_set "$envfile" STORAGE_INIT "1"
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

emit_allowlisted_env() {
  local file="$1"
  if [ ! -f "$file" ]; then
    printf '%s\n' "$(t_msg "(env 文件尚未初始化)" "(env file not initialized)")"
    return 0
  fi
  local allow_key val omitted=0
  while IFS= read -r raw_line || [ -n "$raw_line" ]; do
    raw_line="${raw_line%$'\r'}"
    case "$raw_line" in
      ""|\#*) continue ;;
      *=*) ;;
      *) continue ;;
    esac
    allow_key="${raw_line%%=*}"
    val="${raw_line#*=}"
    case "$allow_key" in
      COMPOSE_PROFILES|APP_TAG|IPTV_PILOT_AI_TAG|MONGODB_SERVER_TAG|WEB_PORT|FFMPEG_BIN|RECORDING_CONCURRENCY|RECORDING_MAX_PER_CHANNEL|RECORDING_ENCODE_ENABLED|RECORDING_ENCODE_BACKEND|ASR_BACKEND|ASR_DEVICE|ASR_CPU_THREADS|LIVE_ASR_ENABLED|WATCH_ENABLED|LLM_PROVIDER|PUSH_PROVIDER|MEDIA_CACHE_MAX_BYTES|STORAGE_INIT)
        printf '%s=%s\n' "$allow_key" "$val"
        ;;
      IPTV_PILOT_IMAGE|IPTV_PILOT_AI_IMAGE)
        case "$val" in
          ghcr.io/karlazx/iptv-pilot|iptv-pilot|iptv-pilot-mac|iptv-pilot-mac-ai)
            printf '%s=%s\n' "$allow_key" "$val"
            ;;
          *)
            printf '%s=<custom-repo-redacted>\n' "$allow_key"
            ;;
        esac
        ;;
      IPTV_DB_PASSWORD|MONGODB_URI|LLM_API_KEY|ARK_API_KEY|OPENAI_API_KEY|SMTP_HOST|SMTP_USERNAME|SMTP_PASSWORD|COZE_BOT_ID|COZE_API_TOKEN|WEB_API_TOKEN|EPG_URLS|M3U_PATH|MODEL_HTTP_PROXY|HTTP_PROXY|HTTPS_PROXY|IPTV_DATA_DIR|M3U_DATA_PATH|RECORDINGS_PATH|LIVE_AUDIO_PATH|MEDIA_CACHE_PATH|MODELS_PATH|BACKUP_PATH|STORAGE_MARKER_ID)
        if [ -n "$val" ]; then
          printf '%s=<set>\n' "$allow_key"
        else
          printf '%s=<unset>\n' "$allow_key"
        fi
        ;;
      *)
        omitted=$((omitted + 1))
        ;;
    esac
  done < "$file"
  printf '%s=%s\n' "$(t_msg "已省略非白名单配置项数量" "omitted_non_allowlisted_keys")" "$omitted"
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
    else
      compose pull --policy missing mongodb web recorder encoder background
    fi
    verify_active_images_platform "$envfile"
    if [ "$mode" = "smart" ]; then
      compose run --rm --no-deps -T asr python -m scripts.fetch_sensevoice_models
    fi
    compose up -d --no-build --wait --wait-timeout 180
    health_check "$local_port"
    url="http://127.0.0.1:${local_port}/"
    info "$(t_msg "IPTVPilot ($mode) 已就绪: $url" "IPTVPilot ($mode) ready at $url")"
    open_url "$url"
    ;;

  stop)
    [ -f "$envfile" ] || fail "$(t_msg "未找到配置文件: $envfile" "Env file not found: $envfile")"
    compose stop
    info "$(t_msg "已停止 $project；录像与 MongoDB 数据已保留。" "Stopped $project. Recordings and MongoDB data are preserved.")"
    ;;

  status)
    [ -f "$envfile" ] || fail "$(t_msg "未找到配置文件: $envfile" "Env file not found: $envfile")"
    local_port="$(env_get "$envfile" WEB_PORT "$default_port")"
    app_tag="$(env_get "$envfile" APP_TAG "$BUNDLE_APP_TAG")"
    profiles_val="$(env_get "$envfile" COMPOSE_PROFILES "$default_profiles")"
    info "$(t_msg "模式: $mode | 项目: $project | 版本: $app_tag | Profiles: ${profiles_val:-none}" "Mode: $mode | Project: $project | Version: $app_tag | Profiles: ${profiles_val:-none}")"
    info "URL: http://127.0.0.1:${local_port}/"
    if health_check "$local_port" 2>/dev/null; then
      info "$(t_msg "健康检查: 正常" "Health: OK")"
    else
      info "$(t_msg "健康检查: 不可达" "Health: unreachable")"
    fi
    compose ps -a
    if [ "$mode" != "demo" ] && [ -d "$data_root" ]; then
      du -sh "$data_root" 2>/dev/null || true
    fi
    ;;

  diagnose)
    diag_fallback=0
    if [ "$mode" != "demo" ] && [ -d "$data_root" ] && dir_is_writable "$data_root"; then
      diag_dir="$data_root/diagnostics"
    else
      diag_dir="$ROOT_DIR/diagnostics"
      [ "$mode" = "demo" ] || diag_fallback=1
    fi
    mkdir -p "$diag_dir"
    diag_file="$diag_dir/diag-$(date -u +%Y%m%dT%H%M%SZ).txt"
    {
      printf '=== %s ===\n' "$(t_msg "IPTVPilot 白名单脱敏诊断报告" "IPTVPilot Allowlist Redacted Diagnostics")"
      printf 'Language: %s\n' "$UI_LANG"
      printf 'Timestamp: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
      printf 'Mode: %s\nProject: %s\nBundle version: %s\n' "$mode" "$project" "$BUNDLE_VERSION"
      printf 'OS/Arch: %s/%s\n' "$(detect_os)" "$(detect_arch)"
      printf 'Expected Docker Platform: %s\n' "$(expected_docker_platform)"
      printf 'CPU/RAM: %s vCPU / %s MiB\n' "$(detect_cpu_cores)" "$(detect_mem_mib)"
      printf 'Docker: %s\n' "$(docker --version 2>/dev/null || printf 'unavailable')"
      printf 'Compose: %s\n' "$(docker compose version --short 2>/dev/null || printf 'unavailable')"
      if [ "$diag_fallback" = "1" ]; then
        printf '%s\n' "$(t_msg "说明: 数据目录不可用或不存在，未执行 mkdir，本报告保存在安装包目录。" "Note: Data directory unavailable or missing; no mkdir performed, report saved in bundle directory.")"
      fi
      printf '\n--- %s ---\n' "$(t_msg "环境预检" "Preflight")"
      (run_preflight 2>&1 || true) | scrub_log_lines
      printf '\n--- %s ---\n' "$(t_msg "白名单安全配置摘要" "Allowlisted Safe Config Summary")"
      emit_allowlisted_env "$envfile"
      printf '\n--- %s ---\n' "$(t_msg "容器状态" "Containers")"
      if [ -f "$envfile" ]; then
        (compose ps -a 2>&1 || true) | scrub_log_lines
        printf '\n--- %s ---\n' "$(t_msg "近期日志摘要（仅脱敏异常/告警/健康行，最多 25 行）" "Recent Log Summary (redacted error/warn/health lines, max 25)")"
        raw_logs="$(compose logs --no-color --tail=80 2>&1 || true)"
        if [ -n "$raw_logs" ]; then
          total_lines="$(printf '%s\n' "$raw_logs" | awk 'END { print NR }')"
          alert_lines="$(printf '%s\n' "$raw_logs" | awk '{ l=tolower($0); if (l ~ /(error|warn|fail|fatal|exception|panic|timeout|unhealthy|refused|oom|killed)/) c++ } END { print c+0 }')"
          printf 'total_lines=%s alert_lines=%s\n' "$total_lines" "$alert_lines"
          printf '%s\n' "$raw_logs" | awk '
            {
              l = tolower($0)
              if (l ~ /(error|warn|fail|fatal|exception|panic|timeout|unhealthy|healthy|refused|oom|killed|500|502|503|401|403|404)/) {
                print
                n++
                if (n >= 25) exit 0
              }
            }
          ' | scrub_log_lines
        else
          printf '(no logs returned)\n'
        fi
      fi
      printf '\n--- %s ---\n' "$(t_msg "排查建议" "Troubleshooting Guide")"
      print_troubleshooting_guide
    } > "$diag_file"
    chmod 600 "$diag_file" 2>/dev/null || true
    info "$(t_msg "白名单脱敏诊断报告已保存: $diag_file" "Allowlist redacted diagnostic report saved: $diag_file")"
    info "$(t_msg "仅导出了白名单安全配置与脱敏日志摘要（已移除原始 URL、主机名、路径、IP 与凭据）。" "Only allowlisted config keys and scrubbed log summaries were written (raw URLs, hosts, paths, IPs, and secrets removed).")"
    ;;

  enable-smart)
    [ "$mode" != "demo" ] || fail "$(t_msg "隔离 Demo 环境不支持启用 smart 模式。" "Cannot enable smart mode on isolated demo environment.")"
    mode="smart"
    if [ "$(env_get "$envfile" STORAGE_INIT)" = 1 ]; then
      check_transition_storage "$envfile"
    fi
    guard_no_active_recordings "$envfile"
    if [ "$skip_preflight" != "true" ]; then
      run_preflight
    fi
    init_env_if_missing
    ensure_data_dirs
    check_transition_storage "$envfile"
    snap="$(snapshot_state before-smart)"
    staged_env="${envfile}.staging.$$"
    cp "$envfile" "$staged_env"
    chmod 600 "$staged_env" 2>/dev/null || true
    trap 'rm -f "$staged_env"' EXIT
    env_set "$staged_env" COMPOSE_PROFILES "compact,ai"
    env_set "$staged_env" ASR_BACKEND "sherpa_sensevoice"
    env_set "$staged_env" WATCH_ENABLED "1"

    if ! compose_with_env "$staged_env" config --quiet; then
      rm -f "$staged_env"
      trap - EXIT
      fail "$(t_msg "smart 模式配置校验失败，正式配置未被修改。" "Smart mode Compose validation failed; live config was left unchanged.")"
    fi
    if ! compose_with_env "$staged_env" pull --policy missing asr; then
      rm -f "$staged_env"
      trap - EXIT
      fail "$(t_msg "拉取 asr 镜像失败，正式配置仍保持 lite 未被修改。请检查网络/代理或镜像仓库后重试。" "Failed to pull asr image; live config remains unchanged in lite mode. Check network/proxy and retry.")"
    fi
    if ! (verify_active_images_platform "$staged_env"); then
      rm -f "$staged_env"
      trap - EXIT
      fail "$(t_msg "asr 镜像平台校验失败，正式配置仍保持 lite 未被修改。" "asr image platform verification failed; live config remains unchanged in lite mode.")"
    fi
    if ! compose_with_env "$staged_env" run --rm --no-deps -T asr python -m scripts.fetch_sensevoice_models; then
      rm -f "$staged_env"
      trap - EXIT
      fail "$(t_msg "SenseVoice 模型下载失败，正式配置仍保持 lite 未被修改。请检查网络/代理后重试。" "SenseVoice model download failed; live config remains unchanged in lite mode. Check network/proxy and retry.")"
    fi

    activate_staged_env
    info "$(t_msg "已升级为 smart 模式（回退快照: $snap）。" "Upgraded to smart mode (snapshot: $snap).")"
    ;;

  disable-smart)
    [ "$mode" != "demo" ] || fail "$(t_msg "隔离 Demo 环境不支持 disable-smart。" "Cannot disable smart mode on isolated demo environment.")"
    [ -f "$envfile" ] || fail "$(t_msg "未找到配置文件: $envfile" "Env file not found: $envfile")"
    check_transition_storage "$envfile"
    staged_env="${envfile}.staging.$$"
    trap 'rm -f "$staged_env"' EXIT
    cp "$envfile" "$staged_env"
    env_set "$staged_env" COMPOSE_PROFILES "compact"
    env_set "$staged_env" ASR_BACKEND "mock"
    env_set "$staged_env" WATCH_ENABLED "0"
    activate_staged_env before-lite
    info "$(t_msg "已切回 lite 模式且确认 asr 已停止；数据已保留（快照: $snap）。" "Reverted to lite mode with asr confirmed stopped; data preserved (snapshot: $snap).")"
    ;;

  backup)
    [ "$mode" != "demo" ] || fail "$(t_msg "backup 仅适用于 lite/smart 安装。" "Backup is for lite/smart installs.")"
    init_env_if_missing
    ensure_data_dirs
    snap="$(snapshot_state backup)"
    run_backup_for_snapshot "$history_dir/$snap"
    info "$(t_msg "备份完成（快照: $snap，已绑定对应归档）。" "Backup complete (snapshot: $snap, archive bound).")"
    ;;

  upgrade)
    target_ver="${extra_args[0]:-}"
    [ -n "$target_ver" ] || fail "$(t_msg "用法: ./iptv-pilot.sh upgrade <版本> [--skip-backup] [--confirm-downgrade] [--confirm-db-downgrade]" "Usage: ./iptv-pilot.sh upgrade <version> [--skip-backup] [--confirm-downgrade] [--confirm-db-downgrade]")"
    target_ver="${target_ver#v}"
    printf '%s' "$target_ver" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+([-.][A-Za-z0-9.]+)?$' || fail "$(t_msg "无效的版本号: $target_ver" "Invalid version tag: $target_ver")"
    [ "$mode" != "demo" ] || fail "$(t_msg "Demo 环境请使用新版本安装包体验。" "Use a fresh portable bundle to run a new demo version.")"
    init_env_if_missing
    guard_no_active_recordings "$envfile"
    target_mongo_tag="$(env_get "$envfile" MONGODB_SERVER_TAG "$BUNDLE_MONGODB_TAG")"
    guard_downgrade_compatibility "$envfile" "$target_ver" "$target_mongo_tag" ""
    if [ "$skip_preflight" != "true" ]; then
      run_preflight
    fi
    ensure_data_dirs
    snap="$(snapshot_state "pre-${target_ver}")"
    if [ "$skip_backup" != "true" ]; then
      run_backup_for_snapshot "$history_dir/$snap"
    else
      write_backup_meta "$history_dir/$snap" "skipped" "" "" ""
      info "$(t_msg "已按 --skip-backup 跳过备份（本快照未绑定任何数据库归档）。" "Skipped backup per --skip-backup (no database archive bound to this snapshot).")"
    fi

    staged_env="${envfile}.staging.$$"
    cp "$envfile" "$staged_env"
    chmod 600 "$staged_env" 2>/dev/null || true
    trap 'rm -f "$staged_env"' EXIT
    env_set "$staged_env" APP_TAG "$target_ver"
    env_set "$staged_env" IPTV_PILOT_AI_TAG "${target_ver}-ai"
    local_profiles="$(env_get "$staged_env" COMPOSE_PROFILES "$default_profiles")"

    if ! compose_with_env "$staged_env" config --quiet; then
      rm -f "$staged_env"
      trap - EXIT
      fail "$(t_msg "目标版本 $target_ver 配置校验失败，正式配置未被修改。" "Target version $target_ver Compose validation failed; live config was left unchanged.")"
    fi
    if has_profile "$local_profiles" "ai"; then
      if ! compose_with_env "$staged_env" pull --policy missing mongodb web recorder encoder background asr; then
        rm -f "$staged_env"
        trap - EXIT
        fail "$(t_msg "拉取目标版本 $target_ver 镜像失败，正式配置未被修改（快照: $snap）。" "Failed to pull images for $target_ver; live config remains unchanged (snapshot: $snap).")"
      fi
    else
      if ! compose_with_env "$staged_env" pull --policy missing mongodb web recorder encoder background; then
        rm -f "$staged_env"
        trap - EXIT
        fail "$(t_msg "拉取目标版本 $target_ver 镜像失败，正式配置未被修改（快照: $snap）。" "Failed to pull images for $target_ver; live config remains unchanged (snapshot: $snap).")"
      fi
    fi
    if ! (verify_active_images_platform "$staged_env"); then
      rm -f "$staged_env"
      trap - EXIT
      fail "$(t_msg "目标版本 $target_ver 镜像平台校验失败，正式配置未被修改（快照: $snap）。" "Image platform verification failed for $target_ver; live config remains unchanged (snapshot: $snap).")"
    fi

    activate_staged_env
    info "$(t_msg "已升级至版本 $target_ver（回退快照: $snap）。" "Upgraded to version $target_ver (rollback snapshot: $snap).")"
    ;;

  rollback)
    [ "$mode" != "demo" ] || fail "$(t_msg "rollback 仅适用于 lite/smart 安装。" "Rollback is for lite/smart installs.")"
    target_snap="${extra_args[0]:-latest}"
    if [ "$target_snap" = "latest" ]; then
      [ -f "$history_dir/latest" ] || fail "$(t_msg "未在 $history_dir 找到任何回退快照。" "No rollback snapshot found in $history_dir.")"
      target_snap="$(tr -d '[:space:]' < "$history_dir/latest")"
    fi
    case "$target_snap" in ""|*[!a-zA-Z0-9._-]*|.|..) fail "Invalid snapshot ID" ;; esac
    snap_dir="$history_dir/$target_snap"
    snap_env="$snap_dir/env.local"
    [ ! -L "$snap_dir" ] && [ ! -L "$snap_env" ] && [ -f "$snap_env" ] || fail "$(t_msg "未找到快照: $target_snap" "Snapshot not found: $target_snap")"

    check_transition_storage "$envfile"
    check_transition_storage "$snap_env"
    target_app_tag="$(env_get "$snap_env" APP_TAG "$BUNDLE_APP_TAG")"
    target_mongo_tag="$(env_get "$snap_env" MONGODB_SERVER_TAG "$BUNDLE_MONGODB_TAG")"
    guard_downgrade_compatibility "$envfile" "$target_app_tag" "$target_mongo_tag" "$target_snap"
    staged_env="${envfile}.staging.$$"
    trap 'rm -f "$staged_env"' EXIT
    cp "$snap_env" "$staged_env"
    chmod 600 "$staged_env"
    activate_staged_env before-rollback
    info "$(t_msg "已回退到快照 $target_snap (APP_TAG=$target_app_tag)。" "Rolled back to snapshot $target_snap (APP_TAG=$target_app_tag).")"
    info "$(t_msg "数据库未被自动修改或清空。" "Database was NOT modified or dropped automatically.")"

    # Read ONLY the archive explicitly bound to this snapshot (never guess latest!).
    backup_meta="$snap_dir/backup.meta"
    b_status="none"
    b_archive=""
    b_sha=""
    if [ -f "$backup_meta" ]; then
      b_status="$(env_get "$backup_meta" BACKUP_STATUS "none")"
      b_archive="$(env_get "$backup_meta" BACKUP_ARCHIVE "")"
      b_sha="$(env_get "$backup_meta" BACKUP_SHA256 "")"
    fi
    if [ "$b_status" = "attached" ] && [ -n "$b_archive" ]; then
      backup_dir="$(env_get "$envfile" BACKUP_PATH "$data_root/backup")"
      host_archive="$backup_dir/$b_archive"
      info "$(t_msg "本快照绑定归档: $b_archive" "Archive bound to this snapshot: $b_archive")"
      [ -z "$b_sha" ] || info "SHA-256 (snapshot): $b_sha"
      if [ -f "$host_archive" ]; then
        cur_sha="$(sha256_file "$host_archive")"
        if [ -n "$b_sha" ] && [ -n "$cur_sha" ] && [ "$cur_sha" != "$b_sha" ]; then
          info "$(t_msg "警告: 归档校验和不匹配（当前=$cur_sha），请勿盲目恢复！" "WARNING: Archive checksum mismatch (current=$cur_sha); do NOT restore blindly!")"
        else
          info "$(t_msg "安全只读核对步骤（先执行 ./iptv-pilot.sh backup 保存当前库，再在挂载了 /data/backup 的 backup 容器中 dry-run 核对）：" "Safe manual verification (run ./iptv-pilot.sh backup first, then dry-run inside the backup container that mounts /data/backup):")"
          info "  docker compose -p $project --env-file $envfile -f docker-compose.yml -f docker-compose.portable.yml --profile maintenance run --rm --entrypoint sh backup -c 'sha256sum /data/backup/$b_archive && mongorestore --uri \"\$MONGODB_URI\" --gzip --archive=/data/backup/$b_archive --dryRun'"
        fi
      else
        info "$(t_msg "警告: 绑定归档文件缺失: $host_archive" "WARNING: Bound archive file is missing: $host_archive")"
      fi
    elif [ "$b_status" = "skipped" ]; then
      info "$(t_msg "本快照创建时跳过了备份（--skip-backup），未关联任何数据库归档，请勿套用其他快照的归档。" "This snapshot skipped backup (--skip-backup); no database archive is bound. Do not restore unrelated archives.")"
    else
      info "$(t_msg "本快照未关联数据库归档，请勿盲目套用其他时间的归档。" "No database archive is bound to this snapshot. Do not restore unrelated archives.")"
    fi
    ;;

  *)
    usage >&2
    fail "$(t_msg "未知命令: $action" "Unknown command: $action")"
    ;;
esac
