<div align="center">

# IPTVPilot

### 运行在个人 NAS 上的开源自托管 AI 直播录播与实时关注系统

面向自有或已获授权的 HLS/M3U 直播与回放流，提供多源容灾录制、7 天免落盘回看与 `30×` 并发采集、`0.31s` 原始 `.ts` 轻量 HLS 秒开、纯 CPU `15×–23×` `SenseVoiceSmall` / 核显 OpenVINO 双引擎本地转写、`19.3×` Intel VAAPI 硬编、Watch 2.0 扩窗降噪追录，以及带原生章节播放器与 4 类轻量扩展挂点的可追溯 AI 摘要。

<p>
  <a href="https://github.com/karlazx/iptv-pilot/actions/workflows/ci.yml"><img src="https://github.com/karlazx/iptv-pilot/actions/workflows/ci.yml/badge.svg" alt="CI"></a>&nbsp;
  <a href="https://github.com/karlazx/iptv-pilot/releases"><img src="https://img.shields.io/github/v/release/karlazx/iptv-pilot?style=flat-square&color=2563EB" alt="Release"></a>&nbsp;
  <a href="LICENSE"><img src="https://img.shields.io/github/license/karlazx/iptv-pilot?style=flat-square" alt="License: Apache-2.0"></a>&nbsp;
  <img src="https://img.shields.io/badge/platform-linux%2Famd64-0EA5E9?style=flat-square" alt="Platform: linux/amd64">&nbsp;
  <img src="https://img.shields.io/badge/Local%20AI-SenseVoice%20%2B%20OpenVINO%20%2B%20VAAPI-10B981?style=flat-square" alt="SenseVoice + OpenVINO + VAAPI">
</p>

<p>
  <a href="https://iptv-pilot.6v1.cn/zh/"><strong>项目官网</strong></a>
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
  <sub><em>基于内置无版权合成测试流录制：Watch 2.0 多路实时监测 &rarr; 命中生成 LLM 快讯与现场截图 &rarr; 点击原生章节或 AI 摘要原话，一键跳回录像对应秒数。</em></sub>
</div>

---

## 为什么做 IPTVPilot？

普通播放器与传统开源 DVR 只负责“把视频录下来”，面对每天几小时的原片，你仍需要手动拉进度条找重点。IPTVPilot 把个人 NAS 打造成一套无人值守、极致省资源的直播留存、回看点播与 AI 信息整理流水线：

| 维度 | 普通播放器 / 手工脚本 | 传统开源 DVR（如 Tvheadend / Jellyfin DVR） | **IPTVPilot（`v0.1.0`）** |
| --- | --- | --- | --- |
| **录制与回放底座** | 断流即废；无回放能力 | 偏重播放与基础预约 | 多源健康评分 + 45s 停滞看门狗 + 无 EPG 钟点录 + **7 天标准 M3U Catchup 免落盘回看（6h 令牌）、近期 EPG 分页检索与 `30×` 并发采集** |
| **未压原片点播** | 苦等整文件转封装 | 依赖全量转码 | **轻量 HLS 边切边播：`3.8 GB` 未压 `.ts` `0.31s` 首片起播（`245×` 提速）** |
| **本地高速转写** | 慢速 CPU 或依赖云端 API | 不内置 | **双引擎可选**：`sherpa-onnx` **`SenseVoiceSmall INT8`**（纯 CPU `15×–23×`、常驻 `~520 MiB`，无核显也能跑飞）**或** Intel OpenVINO / `faster-whisper` |
| **可追溯 AI 摘要** | 人工快进找片段 | 只存原始视频文件 | **紧凑单次直出（省 ~85% LLM 费用）** + **零重复原生章节** + **嵌入式 YouTube 风格章节播放器** + 多动作实体行动芯片 |
| **实时关注 2.0** | 不支持 | 不支持 | **`±60–90s` 完整语境扩窗** + ~500 token 轻量 LLM 降噪（**fail-open** + 误报退额）+ 内嵌截图 HTML 快讯邮件 + 一键/自动追录整档 |
| **NAS 空间与硬件治理** | 软编占满 CPU、录像撑爆硬盘 | 需外挂手工转码与清理脚本 | **`19.3×` Intel VAAPI 凌晨硬编与多段回收** + **默认关闭的「删大文件、永留知识 + 7 天跳在线回放」安全瘦身** |
| **二次开发扩展** | 难以扩展 | 插件偏重或需改核心 | **内置 4 类轻量扩展挂点 + HTTP 契约**，零分叉叠加本地 RAG、OCR 或独立语言微服务 |

---

## 核心能力一览

- **多源容灾录制 + 7 天 Catchup 回放与近期 EPG 检索**：支持浏览器直接上传/粘贴本地 `.m3u`/`.txt` 与按来源批次整批管理，支持首选锁定、45 秒 FFmpeg 停滞看门狗秒切与阶梯冷却；原生支持 7 天免落盘在线回看（`>= 6h` 长效回放令牌 + 自动断点续播）、纯 Python `30×` 有界滑动窗下载（`64 MiB` 内存硬限、零 `/dev/shm`）、跨零点节目归属、近期优先的游标分页搜索以及禁止正在播/未来节目超前补录的安全校验。
- **未压缩 `.ts` `0.31s` 秒开点播**：白天刚录完尚未夜间压缩的大体积 `.ts` 录像，按需启动 `-c copy` 4 秒轻量 HLS 边切边播，带 `MediaReader` 读锁保护与统一 LRU 缓存淘汰。
- **纯 CPU `15×–23×` SenseVoice + Intel 核显双引擎本地转写**：新增 `sherpa-onnx` `SenseVoiceSmall INT8` + `Silero VAD`（4 核 CPU 常驻仅 `~520 MiB`，较 OpenVINO Whisper 核显再提速 `2.2×`、零双语复读幻觉，无核显主机同样高速运行），同时保留 Intel OpenVINO GPU 与 `faster-whisper` 在管理台随时切换。
- **紧凑单次摘要、原生章节与嵌入式章节播放器**：自适应单次直出将 LLM 调用降 `92.3%`、费用直降 `~85.1%`、提速 `7.3×–7.7×` 并持久化精细 Token 账单；同一次调用输出零重复短标题章节与逐字 `evidence.quote` 时间锚点，内置分段章节进度条播放器、全站弹窗返回栈与多动作实体行动芯片。
- **实时关注 Watch 2.0 闭环**：1–8 路并发滚动缓存监测，命中自动绑定当下 EPG 节目并聚合前后 `±60–90s` 完整语境，保留 `max(first_at+90s, ready_at+30s)` 富化宽限并通过副本集事务与 fail-open 轻量 LLM 降噪实现误报自动退额，发送带现场内嵌截图的 HTML 快讯邮件，按规则策略（`关闭` / `仅相关` / `每次命中`）触发整档自动追录。
- **Intel VAAPI 核显硬编与「永留知识」媒体瘦身**：`vaapi_full -> vaapi_swdec -> cpu` 三级回退实测 `19.3×` 倍速，支持凌晨窗口多段压制与原 `.ts` 自动回收；新增默认关闭的每日媒体瘦身巡检，仅回收大体积视频文件、**永久保留转写/摘要/向量知识**，7 天内播放自动无缝降级跳在线回放。

<details>
<summary>📸 界面预览（基于内置无版权合成测试流生成的脱敏实机截图）</summary>

<table width="100%">
<tr>
<td align="center" valign="top" width="50%">
<img src="docs/images/01-live-watch-evidence.png" alt="Watch 2.0 LLM 快讯卡片、完整语境、证据截图与一键追录"><br>
<sub><em>实时关注 Watch 2.0：EPG 节目绑定、LLM 降噪快讯、现场截图与一键追录整档</em></sub>
</td>
<td align="center" valign="top" width="50%">
<img src="docs/images/02-traceable-digest-player.png" alt="可追溯 AI 摘要、原生章节播放器与多动作实体行动芯片"><br>
<sub><em>可追溯 AI 摘要：原生零重复章节、嵌入式分段进度条播放器与多动作实体芯片</em></sub>
</td>
</tr>
<tr>
<td align="center" valign="top" width="50%">
<img src="docs/images/03-sources-failover-health.png" alt="来源批次管理、回放绑定与多候选源健康冷却"><br>
<sub><em>来源批次管理、多候选源健康评分与早退阶梯冷却状态</em></sub>
</td>
<td align="center" valign="top" width="50%">
<img src="docs/images/04-status-vaapi-window.png" alt="系统运行状态、实时队列与凌晨 VAAPI 硬编窗口"><br>
<sub><em>系统运行状态、转写/回放采集队列与凌晨 VAAPI 核显硬编窗口</em></sub>
</td>
</tr>
</table>

</details>

---

## Intel N305 NAS 实测数据

以下数据均在单台低功耗 **Intel Core i3-N305 家庭 NAS**（`linux/amd64`，Docker Compose）上实测获得并记录在公开 Release Notes 中，具体表现随硬件、码率与模型不同而异：

| 实测场景 | 关键实测读数 | 硬件与前提条件 |
| --- | --- | --- |
| **未压 `.ts` 轻量 HLS 秒开** | **`0.31 秒` 首片起播**（较旧整文件重封装 `76.0s` 提速 **`245×`**）；`20.49s` 切完全部 945 片 | `3.80 GB` / `63 分钟` 原始 `.ts`，NVMe 缓存盘 `-c copy` |
| **Catchup 16 并发极速下载** | **`30.0×` 实时倍速（`32.1 MB/s`）**、`100%` 完整（`31 分钟 / 2.08 GB` 耗时 `61.89s`） | 纯 Python 有界滑动窗（`64 MiB` 内存硬限、零 `/dev/shm`、容器常驻 `345 MiB`） |
| **`SenseVoiceSmall INT8` CPU 转写** | **`15×–23×` 实时**，较 OpenVINO Whisper 再提速 **`2.2×`**、内存直降 **`68%`（`~520 MiB`）** | `sherpa-onnx` 4 核 CPU（`AVX-VNNI`）、`batch_size=1`，零双语复读幻觉 |
| **紧凑单次 LLM 摘要** | **调用 `-92.3%`**、**费用直降 `~85.1%`**、**提速 `7.3×–7.7×`** | 4 档长样本（`16m–122m`），全按 100% 非缓存输入计费，`0` 未定位 |
| **Intel VAAPI 核显硬编与回收** | **`19.3×` 实时倍速**（30s `1.56s` 压完，平均 CPU `< 1 核`）；89 条积压预计释放 `~151 GiB` | `/dev/dri/renderD128` `vaapi_full`，凌晨窗口多段原生压制与原 `.ts` 回收 |
| **异常大文件探测防 OOM** | **`0.2 秒` 拒绝**，峰值内存仅 **`4.1 MB`** | 误导入 `1.85 GB` 异常 MP4 流式限流压测 |

---

## 轻量扩展挂点（鼓励二次定制）

IPTVPilot 坚持「清晰公开核心 + 轻量扩展挂点」，无需分叉或改动核心代码，通过 `IPTV_PILOT_EXTENSIONS` 即可接入 4 类扩展点：

1. **FastAPI 路由挂载**：挂载自定义的 `/api/*` 接口。
2. **后台任务注册**：将自定义定时/增量任务无缝并入 `background` 进程。
3. **管理台配置节注册**：在系统设置页直接暴露可热更新的运行参数。
4. **动态前端页面清单**：按 `pages/` 片段声明式挂载新导航菜单、独立页面与摘要详情跟进插槽。

> **真实可扩展实践案例（作者私有栈架构参考）**：在不修改公开核心一行代码的前提下，作者基于这 4 类挂点以及核心暴露的 `complete_json()`、`screen_text_tracks` 和全站深链契约，以极薄叠层挂载了独立的 **ONNX + Qdrant 本地 Hybrid RAG 跨节目带引用问答服务** 与 **轻量局部画面字幕校对流水线**，并通过标准内网 HTTP 契约支持对接任意语言的独立外部微服务（如主动式 AI 情报助手）。欢迎社区开发者按同样模式二开本地知识库、Telegram/飞书/企微机器人或专属分析模块。

---

## 60 秒无源本地体验

Apple Silicon Mac 用户可运行 `./mac.command demo` 并访问 [本机演示](http://127.0.0.1:5191/)。正式使用可双击 `mac.command`。首次会从源码构建，详见 [Mac 部署说明](docs/macos.md)。

手头暂时没有直播流或 LLM Key，也想立刻体验完整界面、Watch 2.0 降噪快讯与原生章节摘要跳转？直接运行内置无版权合成测试流 Demo：

```bash
git clone https://github.com/karlazx/iptv-pilot.git
cd iptv-pilot
docker compose -f docker-compose.yml -f docker-compose.demo.yml up -d
```

打开 `http://localhost:5190`，系统会自动加载无版权合成测试流、演示章节摘要与 Watch 2.0 命中案例。

---

## 快速开始（官方 GHCR 镜像）

### 运行要求
- Docker Engine 与 Docker Compose `>= 2.21`。
- `linux/amd64` Linux 主机或 NAS（`SenseVoiceSmall` 纯 CPU 转写无需独立显卡或核显；Intel OpenVINO ASR 与 VAAPI 硬编按需挂载 `/dev/dri/renderD128`）。
- 自行准备且已获授权的 HLS/M3U 直播/回放流及可选 XMLTV 节目单。

### 拉取官方预构建镜像部署（推荐）

> **极简安装包（无需 Git / 手填 `.env` / 本地编译）**：面向 Linux x86-64 与 Apple Silicon 的版本化双击/单命令安装包，详见 [极简安装指南](docs/portable-install.md)（[English](docs/portable-install.en.md)）。

```bash
git clone https://github.com/karlazx/iptv-pilot.git
cd iptv-pilot
cp .env.example .env
```

编辑 `.env` 完成最小配置：
1. 替换 `IPTV_DB_PASSWORD`，并同步修改 `MONGODB_URI` 中的密码。
2. 将 `/nas/iptv/...` 改为主机上的实际存储目录。
3. 使用带 SBOM 与构建溯源证明的 GHCR 官方镜像（无需漫长本地构建）：
   ```dotenv
   IPTV_PILOT_IMAGE=ghcr.io/karlazx/iptv-pilot
   APP_TAG=0.1.0
   ```
4. 配置 OpenAI 兼容的 LLM 服务；首次冒烟测试可保留默认 `LLM_PROVIDER=mock`。

启动服务：

```bash
docker compose config --quiet
docker compose pull
docker compose up -d
docker compose ps
```

打开 `http://你的_NAS_IP:5190`。全新部署显示 0 个频道是预期状态，可在「系统设置 &rarr; 直播源管理」直接上传本地 `.m3u`/`.txt` 或手动添加自有/授权流，详见 [首次添加直播源](docs/live-sources.md)。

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
- [系统架构](docs/architecture.md) &middot; [REST API](docs/api.md) &middot; [项目路线图](docs/roadmap.md) &middot; [发布说明](docs/releases/)

管理台界面已支持简体中文 / English 自动识别与手动切换（见 [Web 多语言与复用接口说明](docs/web-i18n.md) 与 [独立英文合成体验指南](docs/demo-en.md)）；深度运维文档当前主要使用简体中文。

---

## 本地命令行

可按[安装指南](docs/cli.zh-CN.md)使用 Node.js 22+ 安装包和本地 MCP stdio，或在仓库根目录运行 `pip install ./cli`，按[配对指南](docs/cli.zh-CN.md)签发受限令牌后运行 `iptv-pilot doctor`。可选用[本地技能](skills/iptv-pilot/SKILL.md)。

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
