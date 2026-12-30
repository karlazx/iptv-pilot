<div align="center">

# IPTVPilot

### Self-hosted AI Live Stream DVR & Content Monitor for your NAS

Reliably record &amp; catch up on authorized HLS/M3U streams, play raw `.ts` in `0.31s`, transcribe locally at `15×–23×` on CPU (`SenseVoiceSmall`) or Intel iGPU, filter live keyword alerts with Watch 2.0, and jump straight from native chaptered AI digests to the exact video second — with 4 lightweight plugin hooks for zero-fork extensions.

<p>
  <a href="https://github.com/karlazx/iptv-pilot/actions/workflows/ci.yml"><img src="https://github.com/karlazx/iptv-pilot/actions/workflows/ci.yml/badge.svg" alt="CI"></a>&nbsp;
  <a href="https://github.com/karlazx/iptv-pilot/releases"><img src="https://img.shields.io/github/v/release/karlazx/iptv-pilot?style=flat-square&color=2563EB" alt="Release"></a>&nbsp;
  <a href="LICENSE"><img src="https://img.shields.io/github/license/karlazx/iptv-pilot?style=flat-square" alt="License: Apache-2.0"></a>&nbsp;
  <img src="https://img.shields.io/badge/platform-linux%2Famd64-0EA5E9?style=flat-square" alt="Platform: linux/amd64">&nbsp;
  <img src="https://img.shields.io/badge/Local%20AI-SenseVoice%20%2B%20OpenVINO%20%2B%20VAAPI-10B981?style=flat-square" alt="SenseVoice + OpenVINO + VAAPI">
</p>

<p>
  <a href="https://iptv-pilot.6v1.cn/"><strong>Website</strong></a>
  &nbsp;&middot;&nbsp;
  <a href="#60-second-local-demo"><strong>60s Demo</strong></a>
  &nbsp;&middot;&nbsp;
  <a href="#quick-start-ghcr-images"><strong>Quick Start</strong></a>
  &nbsp;&middot;&nbsp;
  <a href="#real-nas-benchmarks"><strong>Benchmarks</strong></a>
  &nbsp;&middot;&nbsp;
  <a href="#extensibility-open-core-hooks"><strong>Extensibility</strong></a>
  &nbsp;&middot;&nbsp;
  <a href="https://6v1.cn/content/iptv-pilot"><strong>Engineering Log</strong></a>
</p>

<p>
  <strong>English</strong> &middot; <a href="README.zh-CN.md">简体中文</a>
</p>

</div>

> [!IMPORTANT]
> **Legal & Compliance Notice**: IPTVPilot is a neutral, self-hosted software tool for trusted private networks. It does **not** include, host, link to, or provide any IPTV playlists, stream URLs, EPG feeds, or DRM-bypass functionality. Configure only self-owned or properly authorized streams (e.g., local hardware tuners, authorized LAN feeds, or public conference/campus streams) and comply with applicable laws and provider terms.

---

## See It in 30 Seconds

<div align="center">
  <img src="docs/images/demo-hero.gif" alt="IPTVPilot 30-second end-to-end demo (synthetic test stream)" width="880">
  <br>
  <sub><em>Recorded using the built-in royalty-free synthetic test stream: Watch 2.0 real-time monitoring &rarr; keyword hit with LLM flash brief &amp; snapshots &rarr; click any chapter or AI digest quote to jump directly to the video second.</em></sub>
</div>

---

## Why IPTVPilot?

Standard media players and conventional DVRs save raw video files — you still have to scrub through hours of footage to find what mattered. IPTVPilot turns your home NAS into an unattended, resource-efficient live stream archiving, catchup, and AI monitoring pipeline:

| Dimension | Generic Players / Scripts | Traditional Open-Source DVRs | **IPTVPilot (`v0.1.0`)** |
| --- | --- | --- | --- |
| **Recording & Catchup** | Fragile; no catchup support | Focused on live timers | Multi-source health scoring, 45s stall watchdog, no-EPG schedules, **plus 7-day standard M3U Catchup/TVOD playback (6h tokens), recent-first EPG cursor search & `30×` concurrent downloads** |
| **Instant Raw `.ts` Playback** | Wait for full remux | Heavy full transcode | **On-demand lightweight HLS VOD**: `3.8 GB` raw `.ts` starts playing in **`0.31s` (`245×` faster)** |
| **Fast Local Transcription** | Slow CPU Whisper or cloud API | Not built-in | **Dual local ASR backends**: `sherpa-onnx` **`SenseVoiceSmall INT8`** (`15×–23×` on CPU, `~520 MiB` RAM — no iGPU required) **or** Intel OpenVINO / `faster-whisper` |
| **Traceable AI Digests** | Manual scrubbing | Raw video archive only | **Single-pass compact summaries (`-85%` LLM cost)** with **native zero-duplicate chapters**, **inline YouTube-style chapter player**, verbatim quote anchors &amp; multi-action entity chips |
| **Real-Time Watch 2.0** | Not supported | Not supported | **`±60–90s` full-context enrichment**, ~500-token LLM noise filtering (**fail-open** + quota refund), HTML flash-brief emails with inline screenshots &amp; one-click/auto full-program catchup escalation |
| **Storage Lifecycle & Hardware** | Disk fills up quickly | Manual transcode/prune scripts | **`19.3×` Intel VAAPI** overnight multi-part encoding + **opt-in knowledge-preserving media purge** (reclaims video files while keeping transcripts/digests forever &amp; falling back to 7-day catchup) |
| **Custom AI Extensions** | Hard to extend | Heavy plugins or forks | **4 lightweight plugin hooks + HTTP contracts** — layer local RAG, OCR, or independent external microservices without forking core |

---

## Core Capabilities

- **Reliable Recording, 7-Day Catchup & Recent-First EPG Search**: Manage channels with local M3U/TXT upload &amp; batch operations, lock primary sources or enable automatic failover with a 45s FFmpeg stall watchdog and tiered cooldown. Enjoy 7-day diskless M3U Catchup playback (6h long-lived VOD proxy tokens + auto-resume), `30×` bounded-memory (`64 MiB` cap, zero `/dev/shm`) downloads, midnight-overlap daily guides, and recent-first paged EPG search with safe live/upcoming backfill guards.
- **Instant `.ts` Playback (`0.31s` Cold Start)**: Uncompressed `.ts` recordings stream immediately via on-demand `-c copy` 4-second HLS segmentation with `MediaReader` locking and unified LRU cache eviction.
- **Fast Dual-Engine Local ASR (`SenseVoiceSmall` + `OpenVINO`/`Whisper`)**: Choose `sherpa-onnx` `SenseVoiceSmall INT8` + `Silero VAD` (`15×–23×` real-time on 4 CPU cores, `~520 MiB` RAM, zero bilingual repeat hallucinations — works great even without an Intel iGPU) or switch anytime to Intel OpenVINO GPU / `faster-whisper` in Web UI settings.
- **High-Density Native Chapters & Embedded Player**: Compact single-pass LLM summarization cuts calls by `92.3%` and cost by `~85.1%`, tracks per-summary token usage, and outputs native short-title chapters alongside verbatim `evidence.quote` timestamps. Watch inline with a YouTube-style segmented chapter bar, modal back-stack navigation, and multi-action entity chips.
- **Real-Time Content Watch 2.0**: Monitor 1–8 streams concurrently with rolling buffers. Every keyword hit binds the active EPG program, aggregates `±60–90s` of full context, protects enrichment windows (`max(first_at+90s, ready_at+30s)`) with atomic noise-refund transactions and fail-open LLM triage, delivers dual-mode HTML + inline-screenshot flash-brief emails, and supports policy-driven (`off` / `relevant_only` / `always`) catchup escalation.
- **Intel VAAPI Overnight Encoding & Knowledge-Preserving Lifecycle**: Three-tier hardware fallback (`vaapi_full -> vaapi_swdec -> cpu`) at `19.3×` real-time during configurable overnight windows (`01:00–06:30`), plus an opt-in (`enabled=false` by default) daily media-lifecycle sweeper that reclaims large video files while preserving transcripts, digests, and search indexes forever.

<details>
<summary>📸 Interface Previews (captured from royalty-free synthetic test streams)</summary>

<table width="100%">
<tr>
<td align="center" valign="top" width="50%">
<img src="docs/images/01-live-watch-evidence.png" alt="Watch 2.0 LLM flash brief, full context, snapshots, and one-click catchup escalation"><br>
<sub><em>Watch 2.0 hit detail — EPG badge, LLM flash brief, evidence snapshots &amp; one-click catchup escalation</em></sub>
</td>
<td align="center" valign="top" width="50%">
<img src="docs/images/02-traceable-digest-player.png" alt="Traceable AI digest with inline chapter player and multi-action entity chips"><br>
<sub><em>Traceable AI digest — native chapters, inline segmented player &amp; click-to-jump quotes</em></sub>
</td>
</tr>
<tr>
<td align="center" valign="top" width="50%">
<img src="docs/images/03-sources-failover-health.png" alt="Multi-source batch management, catchup binding, and health cooldown"><br>
<sub><em>Batch source management, failover health scores, and tiered cooldown</em></sub>
</td>
<td align="center" valign="top" width="50%">
<img src="docs/images/04-status-vaapi-window.png" alt="System status, live ASR queue, and overnight VAAPI transcode window"><br>
<sub><em>System status, ASR &amp; catchup queues, and overnight VAAPI encoding window</em></sub>
</td>
</tr>
</table>

</details>

---

## Real NAS Benchmarks

All figures below were measured on a single low-power **Intel Core i3-N305 NAS** (`linux/amd64`, Docker Compose) and documented in public release notes. Results vary by hardware, stream bitrate, and model choice:

| Workload | Measured Result | Scope / Conditions |
| --- | --- | --- |
| **Raw `.ts` Lightweight HLS VOD** | **`0.31s` first segment** (`245×` faster vs `76.0s` remux); full 945 segments in `20.49s` | `3.80 GB` / `63 min` unencoded `.ts`, `-c copy` on NVMe cache |
| **Catchup 16-Concurrency Pull** | **`30.0×` real-time (`32.1 MB/s`)**, `100%` complete (`61.89s` for `31m / 2.08 GB`) | Pure Python bounded window (`64 MiB` cap, zero `/dev/shm`, `345 MiB` container RSS) |
| **`SenseVoiceSmall INT8` CPU ASR** | **`15×–23×` real-time**, **`2.2×` faster** than OpenVINO Whisper, **`-68%` RAM (`~520 MiB`)** | `sherpa-onnx` 4 CPU cores (`AVX-VNNI`), `batch_size=1`, zero bilingual repeat hallucinations |
| **Compact Single-Pass LLM Digest** | **`-92.3%` LLM calls**, **`~85.1%` lower cost**, **`7.3×–7.7×` faster** | 4 long samples (`16m–122m`), priced at 100% uncached tokens, `0` unlocated quotes |
| **Intel VAAPI Hardware Encode** | **`19.3×` real-time** (`1.56s` for `30s`, avg CPU `< 1 core`); `~151 GiB` reclaimed | `/dev/dri/renderD128` `vaapi_full`, overnight multi-part `.ts` cleanup |
| **Malformed Media OOM Guard** | **Rejected in `0.2s`**, peak RAM **`4.1 MB`** | Stress-tested with unexpected `1.85 GB` MP4 probe |

---

## Extensibility (Open-Core Hooks)

IPTVPilot is designed so you can build personalized AI workflows **without forking core**. Enable custom packages via `IPTV_PILOT_EXTENSIONS` using 4 lightweight extension points:

1. **FastAPI Router Mounting** — add your own `/api/*` endpoints.
2. **Background Worker Registration** — plug custom scheduled or event-driven tasks into `background`.
3. **Managed Settings Sections** — expose runtime knobs directly in the Web UI settings page.
4. **Dynamic Web Page Manifest** — inject new navigation tabs, HTML/JS page fragments, and summary follow-up slots cleanly.

> **Real-World Extension Example (Author's Private Stack)**: Without modifying a single line of core code, the maintainer uses these 4 hooks plus the core `complete_json()`, `screen_text_tracks`, and Hash deep-link contracts to layer a private **local ONNX + Qdrant Hybrid RAG cited Q&A service**, a **lightweight subprocess RapidOCR hint pipeline**, and orthogonal external microservices (such as a standalone proactive AI assistant via internal HTTP APIs) on top of official GHCR images. You are encouraged to use the same hooks for your own local RAG, Telegram/Slack/Feishu bots, or domain-specific analyzers.

---

## 60-Second Local Demo

On Apple Silicon, run `./mac.command demo` and open the [local demo](http://127.0.0.1:5191/). Double-click `mac.command` for a separate installation. This experimental path builds from source on first use. See the [Mac guide (Chinese)](docs/macos.md).

Want to explore the full UI, Watch 2.0 flash briefs, and chaptered AI digests **without any IPTV stream or LLM API key**? Run the built-in synthetic test stream demo:

```bash
git clone https://github.com/karlazx/iptv-pilot.git
cd iptv-pilot
docker compose -f docker-compose.yml -f docker-compose.demo.yml up -d
```

Open `http://localhost:5190` — preloaded with royalty-free synthetic test streams, mock chaptered digests, and sample Watch 2.0 hits.

---

## Quick Start (GHCR Images)

### Requirements
- Docker Engine &amp; Docker Compose `>= 2.21`
- `linux/amd64` Linux host or NAS (`SenseVoiceSmall` CPU ASR works out of the box without a GPU; Intel OpenVINO ASR &amp; VAAPI hardware encoding optionally use `/dev/dri/renderD128`)
- Your own authorized HLS/M3U streams and optional XMLTV EPG

### Deploy with Official Prebuilt Images (Recommended)

> **Portable Install (No Git / No `.env` / No Build)**: Prefer a single-command or double-click versioned archive for Linux x86-64 and Apple Silicon? See the [Portable Install Guide](docs/portable-install.en.md) ([简体中文](docs/portable-install.md)).

```bash
git clone https://github.com/karlazx/iptv-pilot.git
cd iptv-pilot
cp .env.example .env
```

Edit `.env` to set:
1. `IPTV_DB_PASSWORD` (and keep `MONGODB_URI` in sync).
2. Host storage directories (replace `/nas/iptv/...` with your actual paths).
3. Official GHCR image tag (verified with SBOM &amp; build provenance):
   ```dotenv
   IPTV_PILOT_IMAGE=ghcr.io/karlazx/iptv-pilot
   APP_TAG=0.1.0
   ```
4. Your OpenAI-compatible LLM settings (or keep `LLM_PROVIDER=mock` for initial smoke tests).

Start the stack:

```bash
docker compose config --quiet
docker compose pull
docker compose up -d
docker compose ps
```

Open `http://<YOUR_NAS_IP>:5190`. A fresh deployment starts with `0` channels by design — upload a local M3U/TXT playlist or add your authorized stream under **Settings &rarr; Sources** (see [docs/live-sources.md](docs/live-sources.md)).

Optional Compose overlays:
- Intel OpenVINO iGPU ASR: `-f docker-compose.asr-intel.yml`
- Intel VAAPI hardware encoder: `-f docker-compose.encoder-vaapi.yml`
- Live recording-time analysis: `-f docker-compose.live-analysis.yml`

> [!WARNING]
> Default configuration is intended for a **trusted private LAN**. Do not expose the Web UI or optional `iptv-api` directly to the public internet. See [.github/SECURITY.md](.github/SECURITY.md).

---

## Documentation & UI Language Note

> **Language Note**: The Web UI now supports **English and Simplified Chinese** with browser auto-detection, manual switching, and local persistence (see [Web UI i18n & API](docs/web-i18n.md) and the [Standalone English Synthetic Demo](docs/demo-en.md)). Detailed legacy operations guides below are primarily maintained in **Simplified Chinese**. Community PRs and feedback are welcome.

- [Deployment Guide](docs/deploy.md) &middot; [Runtime Optimization & Targeted Upgrades](docs/runtime-optimization.md)
- [First Live Source Setup](docs/live-sources.md) &middot; [Standalone Clock Schedules (No EPG)](docs/scheduled-recording.md)
- [Live Analysis & Transcription](docs/live-analysis.md) &middot; [Phase 2: Decoupled Transcoding & Traceable Digests](docs/analysis-phase2.md)
- [ASR CPU/GPU Acceleration](docs/asr-acceleration.md) &middot; [Library Pagination & Search](docs/library.md)
- [System Architecture](docs/architecture.md) &middot; [REST API](docs/api.md) &middot; [Roadmap](docs/roadmap.md) &middot; [Releases](docs/releases/)

---

## Local CLI

Choose the [Node.js 22+ tarball and local MCP stdio guide](docs/cli.md) or install the Python client with `pip install ./cli`. Follow the [pairing guide](docs/cli.md) to issue a restricted token and run `iptv-pilot doctor`. Optional [local skill](skills/iptv-pilot/SKILL.md).

## Local Development

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements/base.txt pytest ruff
python -m pytest
ruff check .
```

See [CONTRIBUTING.md](.github/CONTRIBUTING.md), [CODE_OF_CONDUCT.md](.github/CODE_OF_CONDUCT.md), and [Third-Party Notices](docs/third-party-notices.md).

## License

Copyright 2026 karlazx. Licensed under the [Apache License 2.0](LICENSE).
