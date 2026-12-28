# Portable Installation Guide (No Git / Manual `.env` / Local Build)

Run IPTVPilot on compatible Docker hosts from a versioned portable bundle using prebuilt GHCR images (`ghcr.io/karlazx/iptv-pilot`) — **no Git, no manual `.env` editing, and no local Docker build required**.

> **Language**: Simplified Chinese version available at [portable-install.md](portable-install.md). `iptv-pilot.sh` auto-detects system language (`LANG` / `LC_ALL` / `AppleLocale`) and supports explicit `--lang zh` or `--lang en`.

## 1. Download & Quick Start

Download `iptv-pilot-portable-<version>.tar.gz` (or `.zip`) and `SHA256SUMS.txt` from GitHub Releases, verify the checksum, and extract:

- **Apple Silicon macOS (Batch 1)**: double-click `mac.command`, or run `./iptv-pilot.sh start --open` (enforces `DOCKER_DEFAULT_PLATFORM=linux/arm64` and verifies pulled/local images are `linux/arm64`).
- **Linux x86-64 (Batch 1)**: run `./iptv-pilot.sh start`.
- **Isolated Demo**: run `./iptv-pilot.sh --lang en demo start` (isolated project `iptv-pilot-portable-demo`, named volumes, `COMPOSE_PROFILES=compact` with `background` scheduler active, loopback `http://127.0.0.1:5191/`, zero model downloads).
  The launcher language sets the initial sample language only. To choose independently, run `./iptv-pilot.sh --lang en demo config` and set `DEMO_LOCALE=en` or `zh-CN` in `.env.portable-demo.local` before first start. Later language changes leave saved settings and data intact. Legacy files without this key default to Chinese.
  Running `scripts.demo_seed` again fills missing records and preserves edited settings and bookmarks. It also generates missing synthetic media unless you pass `--skip-media`. An explicit `--reset` deletes and reseeds Demo-tagged records, discarding edits to them. Untagged records with matching keys are preserved.

## 2. Modes & Security Defaults

| Mode | Purpose | Key Defaults | Model Download / Re-encode |
| --- | --- | --- | --- |
| `demo` | Isolated royalty-free synthetic stream preview | Project `iptv-pilot-portable-demo`, isolated volumes, `COMPOSE_PROFILES=compact` (runs `background`), `127.0.0.1:5191` | None / Off |
| `lite` (default) | Single-channel recording & 7-day catchup | `COMPOSE_PROFILES=compact`, `RECORDING_CONCURRENCY=1`, `RECORDING_ENCODE_ENABLED=false`, `ASR_BACKEND=mock`, `WATCH_ENABLED=0` | None / Off |
| `smart` (opt-in) | Local CPU `SenseVoiceSmall INT8` ASR & Live Watch | `COMPOSE_PROFILES=compact,ai`, `ASR_BACKEND=sherpa_sensevoice`, `ASR_CPU_THREADS=2`, `WATCH_ENABLED=1` | Downloaded on demand / Re-encode off |

Security & safety defaults:

- Web UI binds strictly to loopback (`127.0.0.1:5190` for Lite/Smart, `127.0.0.1:5191` for Demo).
- MongoDB publishes **no host port** and stores data inside the Docker named volume `portable-db`.
- First run generates a 48-hex-char random `IPTV_DB_PASSWORD` under `umask 077` (`chmod 600` `.env.portable.local`).
- Launcher reconciles `--mode` against saved configuration and refuses silent drift (directing users to `enable-smart` / `disable-smart`).
- Storage mount guard: initialization records `STORAGE_INIT=1` and writes `.iptv-storage-marker`. Missing custom directories, detached disks, or missing markers fail immediately without running `mkdir` onto the system disk.

## 3. Lifecycle & Safe Upgrade Commands

| Command | Action |
| --- | --- |
| `./iptv-pilot.sh [--lang zh\|en] preflight` | Checks Docker, Compose `>= 2.24.4`, OS/arch, single-pass `awk` AVX scan (zero `SIGPIPE`), storage mount marker, local image platforms (`linux/arm64` enforced on Apple Silicon), ports, disk space, and 2C/4GiB advisory |
| `./iptv-pilot.sh config` | Initializes `.env.portable.local` (`chmod 600`) and validates Compose without printing secrets |
| `./iptv-pilot.sh start [--open]` | Runs preflight, pulls prebuilt GHCR images, verifies target platform, starts containers, and checks `/health` |
| `./iptv-pilot.sh stop` | Stops containers while **preserving all recordings and MongoDB data** |
| `./iptv-pilot.sh status` | Prints actual saved mode, version, loopback URL, health status, and containers |
| `./iptv-pilot.sh diagnose [--lang zh\|en]` | Writes an **allowlist-first redacted diagnostic report** (safe config allowlist, `<set>/<unset>` presence markers, scrubbed alert/health log summary with all URLs/hosts/paths/non-loopback IPs/secrets removed) plus common troubleshooting hints; falls back to bundle `diagnostics/` if data dir is unavailable |
| `./iptv-pilot.sh enable-smart [--allow-low-spec]` | Stages `smart` settings, validates, pulls `asr`, checks platform, and fetches SenseVoice weights **before** updating live env (leaves `lite` untouched on failure) |
| `./iptv-pilot.sh disable-smart` | Stops and verifies `asr` is stopped (failing loudly on error) before reverting to `lite` while preserving data |
| `./iptv-pilot.sh backup` | Snapshots state, runs `backup` container, and binds exact archive filename & SHA-256 in snapshot `backup.meta` |
| `./iptv-pilot.sh upgrade <version> [--skip-backup] [--confirm-downgrade] [--confirm-db-downgrade]` | Blocks during active/imminent recordings and unconfirmed downgrades; stages pull & platform check before committing live env (preserves previous env on pull/health failure) |
| `./iptv-pilot.sh rollback [snapshot] [--confirm-downgrade] [--confirm-db-downgrade]` | Guards active recordings & unknown DB/app downgrade compatibility; stops `asr` when returning to `lite`; reads ONLY snapshot-bound `backup.meta` (`--skip-backup` binds none) and prints a safe read-only `sha256sum` + `--dryRun` check inside the `backup` container (**never suggests `--drop` or guessing `latest`**) |

## 4. Device Capability Matrix

| Batch | Platform / Tier | Image Variants | Status |
| --- | --- | --- | --- |
| **Batch 1 (Primary)** | Linux x86-64 (Docker Engine + AVX CPU) | Generic `app` / `ai` (`linux/amd64`) | **Launcher & preflight implemented; live host verification pending** |
| **Batch 1 (Primary)** | Apple Silicon macOS (Docker Desktop) | Generic `app` / `ai` (`linux/arm64`) | **Multi-arch config, ARM64 guard & launcher implemented; live host verification pending** |
| **Separate Intel Overlay** | Intel iGPU hosts (OpenVINO / VAAPI) | `live-normalizer` / `asr-intel` (**`linux/amd64` only**) | Separated from generic images; opt in via `docker-compose.asr-intel.yml` / `docker-compose.encoder-vaapi.yml` |
| **Batch 2 (Planned)** | Windows Home (WSL2 + Docker Desktop) | Generic `app` / `ai` | **Batch 2 (pending verification)** |
| **Batch 2 (Planned)** | Linux ARM64 (SBC / ARM NAS) | Generic `app` / `ai` (`linux/arm64`) | **Batch 2 (pending verification)** |
| **Batch 2 (Planned)** | Cloud-reachable HTTP/HLS single-host | Generic `app` / `ai` | **Batch 2 (pending verification)** |
| **Experimental Tier** | 2 vCPU / 4 GiB RAM | `lite` single-channel only | **Experimental only** (`smart` blocked unless `--allow-low-spec` is passed) |

## 5. Verification Evidence Status

> **Evidence honesty rule**: Config parsing and mocked CLI tests do **not** substitute for real 30-minute capture, catchup playback, restart recovery, or live upgrade/rollback testing.

| Area | Status | Evidence |
| --- | --- | --- |
| Bundle packaging, SHA-256 manifest, tamper check | **Verified** | `scripts/package_portable.py` & `tests/test_portable_install.py` |
| Shell LF endings, `bash -n`, 12,000-line cpuinfo AVX scan, bilingual diagnostics & hints | **Verified (synthetic probes)** | `tests/test_portable_install.py` under Git Bash with stubbed `docker`/`curl` |
| Storage mount-loss / unauthorized path guard (no blind `mkdir`) | **Verified (synthetic dirs)** | `tests/test_portable_install.py` |
| Allowlist-first diagnostics (URL/host/path/IP/prefixed secret/custom env removal) | **Verified (synthetic logs & env)** | `tests/test_portable_install.py` |
| Transactional `enable-smart`/`upgrade`, recording guard, downgrade flags, strict `asr` stop, bound-archive rollback, ARM64 check | **Verified (stubbed CLI)** | `tests/test_portable_install.py` |
| Real Docker Compose validation (incl. Demo `compact`/`background`) in Linux CI | **Pending CI** | Wired into `.github/workflows/ci.yml` |
| Native `linux/amd64,linux/arm64` GHCR image publish & pull | **Pending real release** | Configured in `.github/workflows/release.yml` |
| Live 30-min recording, catchup, restart recovery on Linux x86-64 & Apple Silicon | **Pending real host** | No Docker engine or Apple Silicon available on dev host |
| Live container upgrade & rollback with `backup` container `--dryRun` drill | **Pending real host** | Must be verified on target Docker hosts |

## Relationship to PR #95 (`mac.command`)

When run inside a Git checkout (without `.portable-manifest.json`), `mac.command` keeps PR #95's original source-build workflow ([docs/macos.md](macos.md)). Inside an extracted portable bundle, `mac.command` automatically delegates to `./iptv-pilot.sh` to run prebuilt multi-arch images with zero local build.
