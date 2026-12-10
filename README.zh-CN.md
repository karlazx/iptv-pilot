<div align="center">

# IPTVPilot

### 运行在个人 NAS 上的开源自托管 AI 直播录播与实时关注系统

面向自有或已获授权的 HLS/M3U 直播流，提供多源容灾自动录制、Intel 核显本地语音转写与 19.3x 硬编压制、多路实时关键词关注（自动留存证据片段与截图）以及点击引文秒跳原片的可追溯 AI 摘要，并内置 4 类轻量扩展挂点，支持零分叉定制你的专属 AI 工作流。

<p>
  <a href="https://github.com/karlazx/iptv-pilot/actions/workflows/ci.yml"><img src="https://github.com/karlazx/iptv-pilot/actions/workflows/ci.yml/badge.svg" alt="CI"></a>&nbsp;
  <a href="https://github.com/karlazx/iptv-pilot/releases"><img src="https://img.shields.io/github/v/release/karlazx/iptv-pilot?include_prereleases&style=flat-square&color=2563EB" alt="Release"></a>&nbsp;
  <a href="LICENSE"><img src="https://img.shields.io/github/license/karlazx/iptv-pilot?style=flat-square" alt="License: Apache-2.0"></a>&nbsp;
  <img src="https://img.shields.io/badge/platform-linux%2Famd64-0EA5E9?style=flat-square" alt="Platform: linux/amd64">&nbsp;
  <img src="https://img.shields.io/badge/Intel%20iGPU-OpenVINO%20%2B%20VAAPI-10B981?style=flat-square" alt="Intel OpenVINO + VAAPI">
</p>

<p>
  <a href="https://karlazx.github.io/iptv-pilot/zh/"><strong>项目官网</strong></a>
  &nbsp;&middot;&nbsp;
  <a href="#60-秒无源本地体验"><strong>60 秒体验</strong></a>
  &nbsp;&middot;&nbsp;
  <a href="#快速开始官方-ghcr-镜像"><strong>快速开始</strong></a>
  &nbsp;&middot;&nbsp;
  <a href="#intel-n305-nas-实测数据"><strong>实测性能</strong></a>
  &nbsp;&middot;&nbsp;
  <a href="#轻量扩展挂点鼓励二次定制"><strong>开放扩展</strong></a>
  &nbsp;&middot;&nbsp;
  <a href="https://6v1.cn/content/iptv-pilot"><strong>长期工程实录</strong></a>
</p>

<p>
  <a href="README.md">English</a> &middot; <strong>简体中文</strong>
</p>

</div>

> [!IMPORTANT]
> **合规与免责声明**：IPTVPilot 是面向可信局域网个人自托管的中立开源软件工具，**不内置、不提供、不索引任何直播源、IPTV 订阅或第三方 EPG，也不包含任何加密破解或 DRM 绕过功能**。请仅配置自有或已获明确授权的直播流（如本地硬件调谐器/采集卡、合规内网流或公开会议/技术讲座测试流），并遵守所在地著作权法规与内容服务商条款。

---

## 30 秒看懂核心体验

<div align="center">
  <img src="docs/images/demo-hero.gif" alt="IPTVPilot 30 秒端到端演示（基于无版权合成测试流）" width="880">
  <br>
  <sub><em>基于内置无版权合成测试流录制：多路实时关注监测 &rarr; 词表命中自动保留证据片段与截图 &rarr; 点击 AI 摘要引文一键跳回录像对应秒数。</em></sub>
</div>

---

## 为什么做 IPTVPilot？

普通播放器与传统开源 DVR 只负责“把视频录下来”，面对每天几小时的直播录像，你仍需要手动拉进度条找重点。IPTVPilot 专注于把个人 NAS 变成一套可靠、省资源的直播留存与 AI 信息整理流水线：

| 维度 | 普通播放器 / 手工录屏脚本 | 传统开源 DVR（如 Tvheadend / Jellyfin DVR） | **IPTVPilot** |
| --- | --- | --- | --- |
| **无人值守容灾** | 断流即废；上游清单易覆盖个人整理 | 偏重播放与基础预约 | 频道改名保护 + 多候选源健康评分 + 45s 停滞看门狗原地切源 + 阶梯冷却 |
| **无节目单录制** | 需手工起停 | 强依赖 EPG | 支持 XMLTV 节目单，同时原生支持**无 EPG 独立时段循环录制** |
| **信息获取效率** | 自己快进找片段 | 只存原始视频文件 | **边录边转写（草稿/正式双通道隔离）** + **逐句带时间锚点的可追溯 AI 摘要** |
| **轻量化实时关注** | 不支持 | 不支持 | **多路实时内容关注（Live Watch）**：滚动缓存、词表命中自动存证据片段与截图 |
| **低功耗 NAS 友好** | 软编占满 CPU、录像迅速撑爆硬盘 | 需外挂手工转码脚本 | **Intel OpenVINO 核显 ASR** + **19.3x VAAPI 硬编** + 凌晨窗口压制与原 `.ts` 自动回收 |
| **二次开发扩展** | 难以扩展 | 插件偏重或需改核心 | **内置 4 类轻量扩展挂点**（路由、后台任务、设置节、前端页面），零分叉叠加私有 AI 服务 |

---

## 核心能力一览

- **多源容灾与高可靠录制**：同一频道可维护多条候选线路，支持锁定主源或自动切源；FFmpeg 停滞看门狗 45 秒发现卡流原地秒切、阶梯冷却避免坏源洗白，断流分段自动聚合保留完整时长与缺失估算。
- **有/无 EPG 双模式订阅**：既可导入 XMLTV 按节目单关键词预约，也可对无 EPG 频道创建独立钟点循环录制，并自动裁剪重叠缓冲窗口。
- **多路实时内容关注（Live Watch）**：无需录下全天全部录像，支持配置自定义关键词与专名词表同时盯守多路授权流（可配 1–8 路，Intel N305 实测稳跑 3 路并发）；命中后自动留存前后证据片段与关键帧截图，内置简繁归一、去重与每日通知预算。
- **边录边转写 + 可追溯 AI 摘要**：本地音频旁路追读不拖慢录制；30s 短窗预览草稿与 300s 正式长窗物理隔离，草稿不污染正式摘要与邮件通知；每条摘要要点附逐字原文引文 `evidence.quote` 与时间锚点，在浏览器中一点直达原片对应秒数。
- **Intel 核显加速与自动空间治理**：支持 OpenVINO 核显 Whisper ASR（自动回退 CPU）与 Intel VAAPI 核显硬编（`vaapi_full -> vaapi_swdec -> cpu` 三级自动回退）；支持管理台热配置凌晨转码窗口（如 `01:00–06:30`）、多段录像原生压制与原 `.ts` 安全自动回收。
- **完全自托管与 OpenAI 协议兼容**：媒体与转写全程留在可信局域网内；LLM 兼容任意本地或云端 OpenAI 协议接口，也支持 `LLM_PROVIDER=mock` 离线验收。

<details>
<summary>📸 界面预览（4 张基于无版权合成测试流生成的脱敏截图）</summary>

<table width="100%">
<tr>
<td align="center" valign="top" width="50%">
<img src="docs/images/01-live-watch-evidence.png" alt="实时关注命中与证据截图"><br>
<sub><em>多路实时关注命中：自动留存前后证据片段与关键帧截图</em></sub>
</td>
<td align="center" valign="top" width="50%">
<img src="docs/images/02-traceable-digest-player.png" alt="可追溯 AI 摘要与点击跳回播放"><br>
<sub><em>可追溯 AI 摘要：点击任意原文引文，播放器秒跳原片对应时间点</em></sub>
</td>
</tr>
<tr>
<td align="center" valign="top" width="50%">
<img src="docs/images/03-sources-failover-health.png" alt="多候选直播源与健康度冷却管理"><br>
<sub><em>多候选源管理、健康度评分与早退阶梯冷却状态</em></sub>
</td>
<td align="center" valign="top" width="50%">
<img src="docs/images/04-status-vaapi-window.png" alt="系统状态与凌晨 VAAPI 核显转码窗口"><br>
<sub><em>系统运行状态、实时 ASR 队列与凌晨 VAAPI 硬编窗口感知</em></sub>
</td>
</tr>
</table>

</details>

---

## Intel N305 NAS 实测数据

以下数据均在单台低功耗 **Intel N305 家庭 NAS**（`linux/amd64`，Docker Compose）上实测获得并记录在公开 Release Notes 中，具体表现随硬件、码率与模型不同而异：

| 实测场景 | 关键实测读数 | 硬件与前提条件 |
| --- | --- | --- |
| **Intel VAAPI 核显硬编** | **19.3x 实时倍速**（30s 录像 `1.56s` 压完，平均 CPU `< 1 核`） | `/dev/dri/renderD128` 全硬编（`vaapi_full`），`-live-normalizer` 镜像变体 |
| **多段原生压制与自动回收** | 单条 **`2.71 GB` &rarr; `518.3 MB`**（`86s`）；89 条历史积压预计自动释放 **`~151 GiB`** | 多段逐片 VAAPI 硬编 + 已有 MP4 复用 + ASR 终态后自动回收原 `.ts` |
| **Intel OpenVINO 核显 ASR** | **耗时降低约 49%**（`316s` &rarr; `162s`），CER `12.05%` vs CPU `11.83%` | 100 条人工参考普通话样本（19.4 分钟） |
| **长录像有界内存转写** | **`118 分钟` 完整录像约 `15 分钟` 转完**，`3 GiB` 内存上限零 OOM | 24 个 GPU 窗口连续处理，无 OOM、无 CPU 回退 |
| **异常大文件探测防 OOM** | **`0.2 秒` 拒绝**，峰值内存仅 **`4.1 MB`** | 误导入 `1.85 GB` 异常 MP4 流式限流压测 |

---

## 轻量扩展挂点（鼓励二次定制）

IPTVPilot 在设计上坚持「清晰公开核心 + 轻量扩展挂点」，无需分叉或改动核心代码，只需通过 `IPTV_PILOT_EXTENSIONS` 即可接入 4 类扩展点：

1. **FastAPI 路由挂载**：挂载自定义的 `/api/*` 接口。
2. **后台任务注册**：将自定义定时/增量任务无缝并入 `background` 进程。
3. **管理台配置节注册**：在系统设置页直接暴露可热更新的运行参数。
4. **动态前端页面清单**：按 `pages/` 片段声明式挂载新导航菜单与页面。

> **真实可扩展实践案例（作者私有扩展架构参考）**：在不修改公开核心一行代码的前提下，作者基于这 4 类挂点以及核心暴露的 `complete_json()` 和可选 `screen_text_tracks` 契约，以极薄叠层为自己的 NAS 挂载了独立的 **ONNX + Qdrant 本地 Hybrid RAG 跨节目带引用问答服务** 与 **轻量局部画面字幕校对流水线**。非常鼓励社区开发者按同样模式，结合自身场景二开本地知识库、Telegram/飞书/企微通知机器人或领域专属分析模块。

---

## 60 秒无源本地体验

手头暂时没有直播流或 LLM Key，也想立刻体验完整界面、实时关注命中和摘要时间点跳转？直接运行内置无版权合成测试流 Demo：

```bash
git clone https://github.com/karlazx/iptv-pilot.git
cd iptv-pilot
docker compose -f docker-compose.yml -f docker-compose.demo.yml up -d
```

打开 `http://localhost:5190`，系统会自动加载无版权合成测试流、演示摘要与关键词命中案例。

---

## 快速开始（官方 GHCR 镜像）

### 运行要求
- Docker Engine 与 Docker Compose `>= 2.21`。
- `linux/amd64` Linux 主机或 NAS（Intel OpenVINO ASR 与 VAAPI 硬编需要 `/dev/dri/renderD128`，无核显环境自动回退 CPU）。
- 自行准备且已获授权的 HLS/M3U 直播流及可选 XMLTV 节目单。

### 拉取官方预构建镜像部署（推荐）

```bash
git clone https://github.com/karlazx/iptv-pilot.git
cd iptv-pilot
cp .env.example .env
```

编辑 `.env` 完成最小配置：
1. 替换 `IPTV_DB_PASSWORD`，并同步修改 `MONGODB_URI` 中的密码。
2. 将 `/nas/iptv/...` 改为主机上的实际存储目录。
3. 使用带 SBOM 与构建溯源证明的 GHCR 官方镜像（不再需要漫长的本地构建）：
   ```dotenv
   IPTV_PILOT_IMAGE=ghcr.io/karlazx/iptv-pilot
   APP_TAG=0.1.0-rc.30
   ```
4. 配置 OpenAI 兼容的 LLM 服务；首次冒烟测试可保留默认 `LLM_PROVIDER=mock`。

启动服务：

```bash
docker compose config --quiet
docker compose pull
docker compose up -d
docker compose ps
```

打开 `http://你的_NAS_IP:5190`。全新部署显示 0 个频道是预期状态，可在「系统设置 &rarr; 频道管理」添加自有或授权流，详见 [首次添加直播源](docs/live-sources.md)。

按需叠加官方 Compose Overlay：
- Intel OpenVINO 核显 ASR：`-f docker-compose.asr-intel.yml`
- Intel VAAPI 核显硬编：`-f docker-compose.encoder-vaapi.yml`
- 录制期间实时分析：`-f docker-compose.live-analysis.yml`

> [!WARNING]
> 默认配置仅适用于**可信家庭/局域网内网**，切勿将管理台或可选 `iptv-api` 直接暴露至公网。详见 [安全政策](.github/SECURITY.md)。

---

## 专题文档

- [部署指南](docs/deploy.md) &middot; [紧凑模式、任务恢复与定向升级](docs/runtime-optimization.md)
- [首次添加直播源](docs/live-sources.md) &middot; [独立时段录制（无需节目单）](docs/scheduled-recording.md)
- [录制期间实时转写与增量摘要](docs/live-analysis.md) &middot; [第二期：转码解耦、摘要追溯与断流保留](docs/analysis-phase2.md)
- [ASR CPU/GPU 加速与自动回退](docs/asr-acceleration.md) &middot; [列表分页与检索](docs/library.md)
- [系统架构](docs/architecture.md) &middot; [REST API](docs/api.md) &middot; [项目路线图](docs/roadmap.md) &middot; [变更日志](CHANGELOG.md)

管理台界面、API 提示与深度运维文档当前统一使用简体中文。

---

## 本地开发

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements/base.txt pytest ruff
python -m pytest
ruff check .
```

欢迎阅读 [参与贡献](.github/CONTRIBUTING.md)、[行为准则](.github/CODE_OF_CONDUCT.md) 与 [第三方软件声明](docs/third-party-notices.md)。

## 开源协议

Copyright 2026 karlazx。本项目采用 [Apache License 2.0](LICENSE) 开源。
