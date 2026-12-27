# Standalone English Synthetic Demo & End-to-End Walkthrough

Explore the full IPTVPilot Web UI in **English** with zero external IPTV streams, zero copyright media, and zero LLM API keys.

## 1. Launch the English Demo

```bash
docker compose -f docker-compose.yml -f docker-compose.demo.yml -f docker-compose.demo.en.yml up -d
```

Open <http://127.0.0.1:5190/>.

- Bound to `127.0.0.1` (loopback only) by default.
- Uses isolated Docker named volumes (`demo-*`), leaving host directories untouched.
- Seeds English synthetic channels (`DEMO-TECH`, `DEMO-SCI`, `DEMO-CAMPUS`), transcripts, traceable summaries with verbatim quote anchors, Live Watch rules/hits, subscriptions, and EPG rows via `DEMO_LOCALE=en`.
- First visit auto-detects `en` / `zh-CN` from the browser language; switch manually anytime using the **中文 / EN** pill in the topbar (persisted in `localStorage`).

To re-seed an existing demo database in English:

```bash
docker compose -f docker-compose.yml -f docker-compose.demo.yml -f docker-compose.demo.en.yml run --rm demo-seed python -m scripts.demo_seed --locale en --reset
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

## 3. Stop Demo (Preserving Volumes)

```bash
docker compose -f docker-compose.yml -f docker-compose.demo.yml -f docker-compose.demo.en.yml stop
```

---

## 简体中文简介

使用以下命令启动独立英文合成体验环境（默认仅监听 `127.0.0.1:5190`，使用独立命名卷）：

```bash
docker compose -f docker-compose.yml -f docker-compose.demo.yml -f docker-compose.demo.en.yml up -d
```

打开 <http://127.0.0.1:5190/>，可按以上 5 步完成「章节摘要播放 → 导入 `docs/samples/demo-synthetic-en.m3u` → 创建带 IANA 时区的独立时段订阅 → 节目单搜索与回看 → 运行状态与设置排错」全流程体验。切换顶部 **中文 / EN** 按钮时，当前路由、筛选词、表单草稿、播放进度与订阅时区均会原位保留，真实节目标题、历史摘要与逐字引文保持原文不被改写。
