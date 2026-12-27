# Portable Installation Guide (No Git / Manual `.env` / Local Build)

Run IPTVPilot on compatible Docker hosts from a versioned portable bundle using prebuilt GHCR images (`ghcr.io/karlazx/iptv-pilot`) — **no Git, no manual `.env` editing, and no local Docker build required**.

> **Language**: Simplified Chinese version available at [portable-install.md](portable-install.md).

## 1. Download & Quick Start

Download `iptv-pilot-portable-<version>.tar.gz` (or `.zip`) and `SHA256SUMS.txt` from GitHub Releases, verify the checksum, and extract:

- **Apple Silicon macOS (Batch 1)**: double-click `mac.command`, or run `./iptv-pilot.sh start --open`.
- **Linux x86-64 (Batch 1)**: run `./iptv-pilot.sh start`.
- **Isolated Demo**: run `./iptv-pilot.sh demo start` (isolated project, named volumes, loopback `http://127.0.0.1:5191/`, zero model downloads).

## 2. Modes & Security Defaults

| Mode | Purpose | Key Defaults | Model Download / Re-encode |
| --- | --- | --- | --- |
| `demo` | Isolated royalty-free synthetic stream preview | Project `iptv-pilot-portable-demo`, isolated volumes, `127.0.0.1:5191` | None / Off |
| `lite` (default) | Single-channel recording & 7-day catchup | `COMPOSE_PROFILES=compact`, `RECORDING_CONCURRENCY=1`, `RECORDING_ENCODE_ENABLED=false`, `ASR_BACKEND=mock`, `WATCH_ENABLED=0` | None / Off |
| `smart` (opt-in) | Local CPU `SenseVoiceSmall INT8` ASR & Live Watch | `COMPOSE_PROFILES=compact,ai`, `ASR_BACKEND=sherpa_sensevoice`, `ASR_CPU_THREADS=2`, `WATCH_ENABLED=1` | Downloaded on demand / Re-encode off |

Security defaults:

- Web UI binds strictly to loopback (`127.0.0.1:5190` for Lite/Smart, `127.0.0.1:5191` for Demo).
- MongoDB publishes **no host port** and stores data inside the Docker named volume `portable-db`.
- First run generates a 48-hex-char random `IPTV_DB_PASSWORD` under `umask 077` (`chmod 600` `.env.portable.local`).

## 3. Lifecycle Commands

| Command | Action |
| --- | --- |
| `./iptv-pilot.sh preflight` | Checks Docker, Compose `>= 2.24.4`, OS/arch, MongoDB 8.2 ISA (x86-64 AVX / ARM64), writable storage, port conflicts, free disk space, and 2C/4GiB advisory |
| `./iptv-pilot.sh config` | Initializes `.env.portable.local` (`chmod 600`) and validates Compose without printing secrets |
| `./iptv-pilot.sh start [--open]` | Runs preflight, pulls prebuilt GHCR images, starts containers, and verifies `/health` |
| `./iptv-pilot.sh stop` | Stops containers while **preserving all recordings and MongoDB data** |
| `./iptv-pilot.sh status` | Prints mode, version, loopback URL, health status, containers, and storage usage |
| `./iptv-pilot.sh diagnose` | Writes a **redacted diagnostic report** scrubbing passwords, tokens, API keys, SMTP values, and URL credentials/tokens |
| `./iptv-pilot.sh enable-smart` | Upgrades `lite` → `smart` on demand (snapshots state, pulls `-ai`, fetches SenseVoice weights) |
| `./iptv-pilot.sh disable-smart` | Reverts `smart` → `lite` while preserving data |
| `./iptv-pilot.sh backup` | Snapshots env/manifest and runs the `backup` service to archive MongoDB (`.archive.gz`) |
| `./iptv-pilot.sh upgrade <version>` | Validates semver, snapshots & backs up, pins new image tags, pulls, starts, and checks `/health` |
| `./iptv-pilot.sh rollback [snapshot]` | Restores previous env snapshot/image tags and prints the manual `mongorestore` command (never drops DB automatically) |

## 4. Device Capability Matrix

| Batch | Platform / Tier | Image Variants | Status |
| --- | --- | --- | --- |
| **Batch 1 (Primary)** | Linux x86-64 (Docker Engine + AVX CPU) | Generic `app` / `ai` (`linux/amd64`) | **Launcher & preflight implemented; live host verification pending** |
| **Batch 1 (Primary)** | Apple Silicon macOS (Docker Desktop) | Generic `app` / `ai` (`linux/arm64`) | **Multi-arch config & launcher implemented; live host verification pending** |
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
| Shell LF endings, `bash -n`, preflight logic (AVX/Compose/disk/port/2C4G) | **Verified (stubbed probes)** | `tests/test_portable_install.py` under Git Bash with stubbed `docker`/`curl` |
| Secret-redacted diagnostics | **Verified (synthetic secrets)** | `tests/test_portable_install.py` asserts zero leaked secret values |
| `lite` / `demo` / `enable-smart` / `stop` / `backup` / `upgrade` / `rollback` CLI flow | **Verified (stubbed CLI)** | `tests/test_portable_install.py` |
| Real Docker Compose validation in Linux CI | **Pending CI** | Wired into `.github/workflows/ci.yml` |
| Native `linux/amd64,linux/arm64` GHCR image publish & pull | **Pending real release** | Configured in `.github/workflows/release.yml` |
| Live 30-min recording, catchup, restart recovery on Linux x86-64 & Apple Silicon | **Pending real host** | No Docker engine available on dev host |
| Live container upgrade & rollback with DB restore drill | **Pending real host** | Must be verified on target Docker hosts |

## Relationship to PR #95 (`mac.command`)

When run inside a Git checkout (without `.portable-manifest.json`), `mac.command` keeps PR #95's original source-build workflow ([docs/macos.md](macos.md)). Inside an extracted portable bundle, `mac.command` automatically delegates to `./iptv-pilot.sh` to run prebuilt multi-arch images with zero local build.
