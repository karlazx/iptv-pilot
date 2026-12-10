<div align="center">

# IPTVPilot

### Self-hosted AI Live Stream DVR & Content Monitor for your NAS

Reliably record authorized HLS/M3U streams with multi-source failover, transcribe locally on Intel iGPU, catch real-time keyword hits with evidence clips, and jump straight from traceable AI digests to the exact video timestamp — with lightweight plugin hooks to build your own private AI workflows.

<p>
  <a href="https://github.com/karlazx/iptv-pilot/actions/workflows/ci.yml"><img src="https://github.com/karlazx/iptv-pilot/actions/workflows/ci.yml/badge.svg" alt="CI"></a>&nbsp;
  <a href="https://github.com/karlazx/iptv-pilot/releases"><img src="https://img.shields.io/github/v/release/karlazx/iptv-pilot?include_prereleases&style=flat-square&color=2563EB" alt="Release"></a>&nbsp;
  <a href="LICENSE"><img src="https://img.shields.io/github/license/karlazx/iptv-pilot?style=flat-square" alt="License: Apache-2.0"></a>&nbsp;
  <img src="https://img.shields.io/badge/platform-linux%2Famd64-0EA5E9?style=flat-square" alt="Platform: linux/amd64">&nbsp;
  <img src="https://img.shields.io/badge/Intel%20iGPU-OpenVINO%20%2B%20VAAPI-10B981?style=flat-square" alt="Intel OpenVINO + VAAPI">
</p>

<p>
  <a href="https://karlazx.github.io/iptv-pilot/"><strong>Website</strong></a>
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
  <sub><em>Recorded using the built-in royalty-free synthetic test stream: multi-stream Live Watch &rarr; keyword hit with evidence clip &amp; snapshot &rarr; click an AI digest quote to jump directly to the video timestamp.</em></sub>
</div>

---

## Why IPTVPilot?

Standard media players and conventional DVRs save raw video files — you still have to scrub through hours of footage to find what mattered. IPTVPilot turns your home NAS into a reliable, AI-assisted live stream archiving and monitoring pipeline:

| Dimension | Generic Players / Scripts | Traditional Open-Source DVRs | **IPTVPilot** |
| --- | --- | --- | --- |
| **Unattended Reliability** | Fragile; upstream sync overwrites edits | Focused on playback & basic timers | Channel rename guard, multi-source health scoring, 45s FFmpeg stall watchdog, tiered cooldown |
| **No-EPG Scheduling** | Manual start/stop | Heavily EPG-dependent | Full XMLTV support **plus** standalone clock-based recurring schedules without EPG |
| **Fast Information Retrieval** | Manual scrubbing | Raw video archive only | **Dual-channel live transcription** + **traceable AI digests** anchored to exact timestamps |
| **Lightweight Monitoring** | Not supported | Not supported | **Multi-stream Live Watch**: rolling buffer, keyword/glossary hits auto-save evidence clips & snapshots |
| **Low-Power NAS Efficiency** | CPU-bound software encoding | External DIY transcode scripts | **Intel OpenVINO iGPU ASR** + **19.3x VAAPI hardware encoding** + overnight transcode window & auto `.ts` reclaim |
| **Custom AI Extensions** | Hard to extend | Heavy plugins or forks | **4 lightweight plugin hooks** (routes, background jobs, settings, dynamic UI pages) — extend without forking core |

---

## Core Capabilities

- **Multi-Source Reliable Recording**: Manage channels with multiple candidate URLs, lock primary sources or enable automatic failover, detect silent stalls within 45s, and preserve partial recordings safely on upstream drops.
- **Standalone Schedules (With or Without EPG)**: Subscribe by XMLTV keywords/program rules or create independent time-slot recordings for streams that have no EPG.
- **Multi-Stream Real-Time Content Watch (`Live Watch`)**: Monitor multiple authorized streams simultaneously (1–8 configurable; 3 concurrent streams verified on Intel N305) using rolling buffers. When speech matches your custom keyword/glossary rules, IPTVPilot automatically retains surrounding evidence clips, captures keyframe snapshots, deduplicates alerts, and respects daily notification budgets.
- **Live Transcription & Traceable AI Digests**: Local audio tap reads growing recordings without adding recording backpressure. Short-window live preview drafts (30s) and formal long-window transcripts (300s) are strictly isolated. Every formal digest point carries a verbatim `evidence.quote` linked to the exact playback timestamp.
- **Intel iGPU Acceleration & Space Reclamation**: Optional OpenVINO iGPU Whisper ASR with automatic CPU fallback, plus Intel VAAPI hardware encoding (`vaapi_full -> vaapi_swdec -> cpu` fallback), configurable overnight transcode windows (e.g., `01:00–06:30`), native multi-part MP4 compression, and safe `.ts` original reclamation.
- **100% Local-First & OpenAI-Compatible**: Media and transcripts stay inside your trusted LAN. Plug in any local or cloud OpenAI-compatible LLM provider, or run `LLM_PROVIDER=mock` offline.

<details>
<summary>📸 Interface Previews (4 screenshots captured from synthetic test streams)</summary>

<table width="100%">
<tr>
<td align="center" valign="top" width="50%">
<img src="docs/images/01-live-watch-evidence.png" alt="Live Watch keyword hit with evidence clip and snapshot"><br>
<sub><em>Real-time Live Watch hits with auto-saved evidence clips &amp; snapshots</em></sub>
</td>
<td align="center" valign="top" width="50%">
<img src="docs/images/02-traceable-digest-player.png" alt="Traceable AI digest with clickable video timestamp jump"><br>
<sub><em>Traceable AI digest — click any quote to jump straight to that second</em></sub>
</td>
</tr>
<tr>
<td align="center" valign="top" width="50%">
<img src="docs/images/03-sources-failover-health.png" alt="Multi-source channel management and health cooldown"><br>
<sub><em>Multi-source management, health scores, and tiered failover cooldown</em></sub>
</td>
<td align="center" valign="top" width="50%">
<img src="docs/images/04-status-vaapi-window.png" alt="System status and Intel VAAPI overnight transcode window"><br>
<sub><em>System status, live ASR queue, and overnight VAAPI encoding window</em></sub>
</td>
</tr>
</table>

</details>

---

## Real NAS Benchmarks

All figures below were measured on a single low-power **Intel N305 NAS** (`linux/amd64`, Docker Compose) and documented in public release notes. Results vary by hardware, stream bitrate, and model choice:

| Workload | Measured Result | Scope / Conditions |
| --- | --- | --- |
| **Intel VAAPI Hardware Encode** | **19.3x real-time** (`1.56s` for `30s` clip, avg CPU `< 1 core`) | `vaapi_full` on `/dev/dri/renderD128`, `-live-normalizer` variant |
| **Multi-Part Encode & Auto-Reclaim** | **`2.71 GB` &rarr; `518.3 MB`** in `86s`; `~151 GiB` reclaimed across 89 backlog items | Native multi-part VAAPI + automatic `.ts` cleanup after ASR terminal state |
| **Intel OpenVINO iGPU ASR** | **-49% latency** (`316s` &rarr; `162s`), CER `12.05%` vs CPU `11.83%` | 100 manually verified Mandarin clips (19.4 min) |
| **Long-Form Bounded ASR** | **`118 min` recording in `~15 min`** within `3 GiB` RAM cap | 24 GPU windows, zero OOM, zero fallback |
| **Malformed Media OOM Guard** | **Rejected in `0.2s`**, peak RAM **`4.1 MB`** | Stress-tested with unexpected `1.85 GB` MP4 probe |

---

## Extensibility (Open-Core Hooks)

IPTVPilot is designed so you can build personalized AI workflows **without forking core**. Enable custom packages via `IPTV_PILOT_EXTENSIONS` using 4 lightweight extension points:

1. **FastAPI Router Mounting** — add your own `/api/*` endpoints.
2. **Background Worker Registration** — plug custom scheduled or event-driven tasks into `background`.
3. **Managed Settings Sections** — expose runtime knobs directly in the Web UI settings page.
4. **Dynamic Web Page Manifest** — inject new navigation tabs and HTML/JS page fragments cleanly.

> **Real-World Extension Example (Author's Private Stack)**: Without modifying a single line of core code, the maintainer uses these exact 4 hooks plus the core `complete_json()` and optional `screen_text_tracks` contracts to layer a private **local ONNX + Qdrant Hybrid RAG Q&A service** (cross-recording cited answers) and a **lightweight subprocess OCR hint pipeline** on top of official GHCR images. You are encouraged to use the same hooks to add your own local RAG, custom Telegram/Slack/Feishu bots, or domain-specific analyzers.

---

## 60-Second Local Demo

Want to explore the full UI, Live Watch hits, and timestamp-linked AI digests **without any IPTV stream or LLM API key**? Run the built-in synthetic test stream demo:

```bash
git clone https://github.com/karlazx/iptv-pilot.git
cd iptv-pilot
docker compose -f docker-compose.yml -f docker-compose.demo.yml up -d
```

Open `http://localhost:5190` — preloaded with royalty-free synthetic test streams, mock digests, and sample keyword hits.

---

## Quick Start (GHCR Images)

### Requirements
- Docker Engine & Docker Compose `>= 2.21`
- `linux/amd64` Linux host or NAS (Intel VAAPI / OpenVINO acceleration requires `/dev/dri/renderD128`; CPU fallback works out of the box)
- Your own authorized HLS/M3U streams and optional XMLTV EPG

### Deploy with Official Prebuilt Images (Recommended)

```bash
git clone https://github.com/karlazx/iptv-pilot.git
cd iptv-pilot
cp .env.example .env
```

Edit `.env` to set:
1. `IPTV_DB_PASSWORD` (and keep `MONGODB_URI` in sync).
2. Host storage directories (replace `/nas/iptv/...` with your actual paths).
3. Official GHCR image tag (verified with SBOM & build provenance):
   ```dotenv
   IPTV_PILOT_IMAGE=ghcr.io/karlazx/iptv-pilot
   APP_TAG=0.1.0-rc.30
   ```
4. Your OpenAI-compatible LLM settings (or keep `LLM_PROVIDER=mock` for initial smoke tests).

Start the stack:

```bash
docker compose config --quiet
docker compose pull
docker compose up -d
docker compose ps
```

Open `http://<YOUR_NAS_IP>:5190`. A fresh deployment starts with `0` channels by design — add your authorized stream under **Settings &rarr; Channel Management** or follow [docs/live-sources.md](docs/live-sources.md).

Optional Compose overlays:
- Intel OpenVINO iGPU ASR: `-f docker-compose.asr-intel.yml`
- Intel VAAPI hardware encoder: `-f docker-compose.encoder-vaapi.yml`
- Live recording-time analysis: `-f docker-compose.live-analysis.yml`

> [!WARNING]
> Default configuration is intended for a **trusted private LAN**. Do not expose the Web UI or optional `iptv-api` directly to the public internet. See [.github/SECURITY.md](.github/SECURITY.md).

---

## Documentation & UI Language Note

> **Language Note**: While this entry README and the project landing page are available in English, the Web UI, API prompts, and detailed operations guides below are currently maintained in **Simplified Chinese**. Community PRs and feedback are welcome.

- [Deployment Guide](docs/deploy.md) &middot; [Runtime Optimization & Targeted Upgrades](docs/runtime-optimization.md)
- [First Live Source Setup](docs/live-sources.md) &middot; [Standalone Clock Schedules (No EPG)](docs/scheduled-recording.md)
- [Live Analysis & Transcription](docs/live-analysis.md) &middot; [Phase 2: Decoupled Transcoding & Traceable Digests](docs/analysis-phase2.md)
- [ASR CPU/GPU Acceleration](docs/asr-acceleration.md) &middot; [Library Pagination & Search](docs/library.md)
- [System Architecture](docs/architecture.md) &middot; [REST API](docs/api.md) &middot; [Roadmap](docs/roadmap.md) &middot; [Changelog](CHANGELOG.md)

---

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
