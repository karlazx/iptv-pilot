# Standalone English Synthetic Demo & End-to-End Walkthrough

Explore the full IPTVPilot Web UI in **English** with zero external IPTV streams, zero copyright media, zero AI containers, and zero LLM API keys.

## Isolation & Image Tag Notes

- **Isolated Compose project & port**: Uses project name `iptv-pilot-demo-en` (never `iptv-pilot`), loopback port `127.0.0.1:5192`, isolated MongoDB database `iptv_pilot_demo_en`, and isolated named volumes (`demo-*`), so an existing deployment is never touched or recreated.
- **Isolated env file**: Passes `--env-file config/demo-en.env` so Docker Compose never reads a host `.env` file containing real credentials or `COMPOSE_PROFILES`.
- **Compact scheduler without AI**: Activates `COMPOSE_PROFILES=compact` so the `background` scheduler (`scheduler,llm,push,watch,watch-delivery,watch-evidence,watch-enrichment`) runs for subscriptions and walkthrough flows, while excluding `asr` / AI workers and disabling `epg-engine` (which requires external/local `EPG_URLS`).
- **Image tag note**: The currently published `ghcr.io/karlazx/iptv-pilot:0.1.0` image predates Web UI i18n and the English seed baked into the image. Therefore, the overlay defaults to building `iptv-pilot-demo-en:local` from this checkout via `up -d --build`. Once a future release tag includes i18n, you can pass `DEMO_EN_IMAGE=ghcr.io/karlazx/iptv-pilot DEMO_EN_TAG=<release>` with `--no-build`.

## 1. Validate Config & Launch the English Demo

Validate the rendered Compose stack first:

```bash
COMPOSE_PROFILES=compact docker compose -p iptv-pilot-demo-en --env-file config/demo-en.env -f docker-compose.yml -f docker-compose.demo.yml -f docker-compose.demo.en.yml config --services
```

Launch the isolated English demo (builds `iptv-pilot-demo-en:local` on first run):

```bash
COMPOSE_PROFILES=compact docker compose -p iptv-pilot-demo-en --env-file config/demo-en.env -f docker-compose.yml -f docker-compose.demo.yml -f docker-compose.demo.en.yml up -d --build
```

Open <http://127.0.0.1:5192/>.

- Seeds English synthetic channels (`DEMO-TECH`, `DEMO-SCI`, `DEMO-CAMPUS`), transcripts, traceable summaries with verbatim quote anchors, Live Watch rules/hits, subscriptions, and EPG rows via `scripts.demo_seed --locale en` (`DEMO_LOCALE=en`).
- First visit auto-detects `en` / `zh-CN` from the browser language; switch manually anytime using the **中文 / EN** pill in the topbar (persisted in `localStorage`).

To re-seed the existing English demo database cleanly:

```bash
COMPOSE_PROFILES=compact docker compose -p iptv-pilot-demo-en --env-file config/demo-en.env -f docker-compose.yml -f docker-compose.demo.yml -f docker-compose.demo.en.yml run --rm demo-seed python -m scripts.demo_seed --locale en --reset
```

## 2. Guided End-to-End Walkthrough

1. **Inspect Chaptered Digest & Verbatim Quotes (`#/summaries`)**
   - Open *Open Source Tech Summit 2026: Low-Power NAS AI DVR*.
   - Click a chapter row or quote timestamp to launch the inline player.
   - Toggle **中文 / EN** in the topbar: UI chrome updates in place while the active `<video>` element stays mounted at the same timestamp, and original program titles, summaries, and quotes remain unchanged.
2. **Import Synthetic M3U Source (`#/sources`)**
   - Click **Import M3U / Catchup** → **Upload file** → select `docs/samples/demo-synthetic-en.m3u`.
   - Choose *Bind catchup templates only* (or *Import as backup live lines*), click **Preview matches**, review matched rows, then click **Confirm import**.
3. **Create a Timezone-Aware Subscription (`#/subscriptions`)**
   - Click **New subscription**, switch *Match mode* to **Clock schedule (no EPG)**, set *Rule timezone (IANA)* (e.g., `America/New_York` or `UTC`), select weekdays, and click **Preview next 7 days**.
   - Toggle **中文 / EN** mid-draft: your unsaved name, selected weekdays, and timezone are preserved.
4. **Guide Search & Catchup Playback (`#/epg`)**
   - Select `DEMO-TECH` or search across all channels (`Recent` / `Older history`).
   - Click **Replay** on an ended catchup entry or **Custom range replay / pull** for diskless playback.
5. **Troubleshooting & Runtime Settings (`#/status` & `#/system`)**
   - Check processing queues, catchup health, media lifecycle policy, and push events under **Status**.
   - Inspect live buffer profile, compression schedule, and managed settings under **General Settings**. Unsaved field drafts persist across language switches.

## 3. Stop or Clean Up the English Demo

Stop containers while preserving demo volumes:

```bash
COMPOSE_PROFILES=compact docker compose -p iptv-pilot-demo-en --env-file config/demo-en.env -f docker-compose.yml -f docker-compose.demo.yml -f docker-compose.demo.en.yml stop
```

Optional full cleanup (removes **only** `iptv-pilot-demo-en` containers and named volumes):

```bash
COMPOSE_PROFILES=compact docker compose -p iptv-pilot-demo-en --env-file config/demo-en.env -f docker-compose.yml -f docker-compose.demo.yml -f docker-compose.demo.en.yml down -v
```

---

## 简体中文简介

独立英文合成体验环境使用专用项目名 `iptv-pilot-demo-en`、专用配置文件 `config/demo-en.env`（不读取宿主机 `.env`）、回环端口 `127.0.0.1:5192`、独立数据库 `iptv_pilot_demo_en` 与 `compact` 调度（启动 `background` 中的 `scheduler,llm,push,watch*`，不启 `asr`/AI，也不启用依赖外部 `EPG_URLS` 的 `epg-engine`）。由于已发布的 `ghcr.io/karlazx/iptv-pilot:0.1.0` 早于多语言与英文种子入库，默认使用当前源码本地构建 `iptv-pilot-demo-en:local`；待后续正式版本镜像包含多语言后再通过 `DEMO_EN_IMAGE` / `DEMO_EN_TAG` 搭配 `--no-build` 切换。

检查服务列表并启动：

```bash
COMPOSE_PROFILES=compact docker compose -p iptv-pilot-demo-en --env-file config/demo-en.env -f docker-compose.yml -f docker-compose.demo.yml -f docker-compose.demo.en.yml config --services
COMPOSE_PROFILES=compact docker compose -p iptv-pilot-demo-en --env-file config/demo-en.env -f docker-compose.yml -f docker-compose.demo.yml -f docker-compose.demo.en.yml up -d --build
```

打开 <http://127.0.0.1:5192/>，按以上 5 步完成「章节摘要播放 → 导入 `docs/samples/demo-synthetic-en.m3u` → 创建带 IANA 时区的独立时段订阅 → 节目单搜索与回看 → 运行状态与设置排错」全流程体验。重置英文种子、保留卷停机与可选彻底清理命令如下：

```bash
COMPOSE_PROFILES=compact docker compose -p iptv-pilot-demo-en --env-file config/demo-en.env -f docker-compose.yml -f docker-compose.demo.yml -f docker-compose.demo.en.yml run --rm demo-seed python -m scripts.demo_seed --locale en --reset
COMPOSE_PROFILES=compact docker compose -p iptv-pilot-demo-en --env-file config/demo-en.env -f docker-compose.yml -f docker-compose.demo.yml -f docker-compose.demo.en.yml stop
COMPOSE_PROFILES=compact docker compose -p iptv-pilot-demo-en --env-file config/demo-en.env -f docker-compose.yml -f docker-compose.demo.yml -f docker-compose.demo.en.yml down -v
```
