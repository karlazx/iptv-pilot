#!/bin/bash
# Finder entry point for Apple Silicon. No host Python, Homebrew or GNU sed required.
set -euo pipefail
cd "$(dirname "$0")"
export PATH="$HOME/.docker/bin:/Applications/Docker.app/Contents/Resources/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
umask 077

# Inside a versioned portable bundle, delegate directly to prebuilt-image launcher.
if [ -f ".portable-manifest.json" ] && [ -f "./iptv-pilot.sh" ]; then
  if [ "$#" -eq 0 ]; then
    exec bash ./iptv-pilot.sh start --open
  fi
  exec bash ./iptv-pilot.sh "$@"
fi

fail() { echo "$*" >&2; exit 1; }
open_browser=false
if [ "$#" -eq 0 ]; then open_browser=true; fi
project=iptv-pilot-mac
envfile=.env.mac.local
port=5190
profiles=compact,ai
files=(-f docker-compose.yml)
if [ "${1:-}" = demo ]; then
  shift
  project=iptv-pilot-mac-demo
  envfile=.env.mac-demo.local
  port=5191
  profiles=""
  files+=(-f docker-compose.demo.yml)
fi
files+=(-f docker-compose.macos.yml)
action=${1:-start}
case "$action" in
  start|stop|status|build|config) ;;
  *) fail "Usage: ./mac.command [demo] [start|stop|status|build|config]" ;;
esac
command -v docker >/dev/null || fail "请先安装 Docker Desktop 并完成首次启动。"
# Do not accidentally import a NAS profile, database or architecture from the shell.
unset COMPOSE_PROFILES MONGODB_URI MONGODB_DATABASE IPTV_DB_USER IPTV_DB_PASSWORD
unset IPTV_PILOT_IMAGE IPTV_PILOT_AI_IMAGE APP_TAG IPTV_PILOT_AI_TAG WEB_PORT
unset ASR_TAG WEB_TAG BACKGROUND_TAG RECORDER_TAG ENCODER_TAG
export DOCKER_DEFAULT_PLATFORM=linux/arm64
if [ "$action" != config ]; then
  endpoint=$(docker context inspect --format '{{.Endpoints.docker.Host}}')
  case "${DOCKER_HOST:-$endpoint}" in
    unix://*) ;;
    *) fail "请先切换到本机 Docker Desktop。" ;;
  esac
  if ! docker info >/dev/null 2>&1; then
    case "$action" in
      start|build) docker desktop start --timeout 120 ;;
      *) fail "Docker Desktop 未运行。" ;;
    esac
  fi
  case "$(docker info --format '{{.OSType}}/{{.Architecture}}')" in
    linux/arm64|linux/aarch64) ;;
    *) fail "此入口需要 Apple Silicon 上的 Linux ARM64 引擎。" ;;
  esac
fi

if [ ! -e "$envfile" ]; then
  case "$action" in stop|status) fail "未找到 $envfile，请检查项目目录。" ;; esac
  password=$(openssl rand -hex 24)
  (set -C; cat > "$envfile" <<EOF
COMPOSE_PROFILES=$profiles
IPTV_PILOT_IMAGE=iptv-pilot-mac
APP_TAG=local
IPTV_PILOT_AI_IMAGE=iptv-pilot-mac-ai
IPTV_PILOT_AI_TAG=local
WEB_PORT=$port
IPTV_DB_PASSWORD=$password
MONGODB_URI=mongodb://iptv_user:$password@mongodb:27017/iptv_pilot?authSource=iptv_pilot&replicaSet=rs0
M3U_DATA_PATH=./data/mac/m3u
RECORDINGS_PATH=./data/mac/recordings
LIVE_AUDIO_PATH=./data/mac/live-audio
MEDIA_CACHE_PATH=./data/mac/media-cache
MODELS_PATH=./data/mac/models
BACKUP_PATH=./data/mac/backup
MEDIA_CACHE_MAX_BYTES=2147483648
RECORDING_ENCODE_ENABLED=false
RECORDING_ENCODE_BACKEND=cpu
RECORDING_CONCURRENCY=1
ASR_BACKEND=sherpa_sensevoice
ASR_CPU_THREADS=2
LIVE_ASR_ENABLED=0
WATCH_ENABLED=1
LLM_PROVIDER=mock
PUSH_PROVIDER=none
EOF
  )
fi
[ -s "$envfile" ] || fail "$envfile 为空，请先检查配置。"
compose() {
  docker compose -p "$project" --env-file "$envfile" "${files[@]}" "$@"
}
case "$action" in
  config) compose config --quiet; compose config --services; exit ;;
  stop) compose stop; exit ;;
  status) compose ps -a; exit ;;
esac

compose config --quiet
if [ -n "$profiles" ]; then
  mkdir -p data/mac/{m3u/epg,recordings,live-audio,media-cache,models,backup}
  if [ ! -e data/mac/m3u/epg/epg.xml ]; then
    printf '%s\n' '<tv></tv>' > data/mac/m3u/epg/epg.xml
  fi
fi
build_image() {
  local platform
  platform=$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$2" 2>/dev/null || true)
  if [ "$action" = build ] || [ "$platform" != linux/arm64 ]; then
    compose build "$1"
  fi
}
build_image web iptv-pilot-mac:local
services=$(compose config --services)
if grep -qx asr <<< "$services"; then
  build_image asr iptv-pilot-mac-ai:local
  if [ "$action" = start ]; then
    compose run --rm --no-deps -T asr python -m scripts.fetch_sensevoice_models
  fi
fi
if [ "$action" = build ]; then exit 0; fi
compose pull --policy missing mongodb
compose up -d --no-build --pull never --wait --wait-timeout 180
url="http://$(compose port web 8080)"
curl --noproxy '*' --fail --silent --show-error "$url/health" >/dev/null
echo "IPTVPilot $url"
if [ "$open_browser" = true ]; then open "$url"; fi
