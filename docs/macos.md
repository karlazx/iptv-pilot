# 在 Apple Silicon Mac 上使用 Docker Desktop

> **免编译极简安装包**：如需无需 Git、无需本地编译的预构建多架构版本化安装包（支持 `lite` / `smart` / `demo`、`preflight`、`diagnose`、`backup` / `upgrade` / `rollback`），请参阅 [极简安装指南](portable-install.md)（[English](portable-install.en.md)）。当 `mac.command` 位于解压后的版本化安装包内（存在 `.portable-manifest.json`）时，会自动委托给 `./iptv-pilot.sh`；在 Git 源码目录中仍保留下方 PR #95 的源码构建流程。

本方案面向 Mac mini 等 Apple Silicon 主机，处于实验阶段。应用和转写镜像在本机从源码构建成 `linux/arm64`，MongoDB 使用多架构官方镜像。无需 Rosetta、本机 Python 或 Intel 显卡。首次构建还需要联网获取依赖，耗时取决于网络。

## 第一次运行

1. 安装 Docker Desktop 并完成首次启动。建议给 Docker 虚拟机分配 6 个 CPU 核心和 8 GiB 内存作为起点。Compose 需支持 `!override`（2.24.4 或更高）。
2. 用 Git 克隆仓库，在 Finder 中双击根目录的 `mac.command`。也可在终端运行 `./mac.command start`。如果下载的压缩包没有保留执行权限，可以运行 `bash mac.command start`。
3. 打开 [本机管理台](http://127.0.0.1:5190/)。进入「系统设置 → 直播源管理」，上传自有或已获授权的 M3U / TXT 文件。没有节目单时也能按时段录制。

首次启动会生成仅当前用户可读写的 `.env.mac.local`，并下载 SenseVoiceSmall INT8 和 Silero VAD。录制与语音识别在本机进行。默认一次录制一路，录制结束后使用 CPU 转写。默认启用关注入口，未配置规则时不会主动监听频道。向量检索、录像重编码、录制中实时转写、外部推送均关闭。摘要默认为 `mock`，需要真实摘要时在「通用设置」配置大模型。使用云端模型时，相关节目文本会发送给服务商。

### 先体验模拟节目

在仓库根目录运行 `./mac.command demo`，打开 [演示管理台](http://127.0.0.1:5191/#/summaries)。Demo 使用内置测试流、预置摘要与独立数据卷，不下载语音模型。用 `./mac.command demo stop` 停止。两套环境共用本机构建的应用镜像，使用不同 Compose 项目和配置文件。

## 日常操作

| 命令 | 用途 |
| --- | --- |
| `./mac.command config` | 初始化配置，校验并列出服务，不启动容器 |
| `./mac.command start` | 构建缺失镜像，启动服务，等待健康检查 |
| `./mac.command status` | 检查容器状态。一次性初始化任务应显示 Exited (0) |
| `./mac.command stop` | 停止正式服务并保留数据 |
| `./mac.command build` | 源码更新后重建镜像，随后执行 start 应用更新 |

所有操作均可在 `mac.command` 后插入 `demo` 选择演示环境。升级前请备份数据库、配置和重要录像。每台 Docker 主机默认使用固定的项目名，不要从多个副本同时启动同名项目。

## 存储与家庭服务器

- 正式库在 Docker 命名卷 `iptv-pilot-mac_mac-db` 中。不要删除卷或重置 Docker Desktop。数据库仅供内部网络使用，未发布宿主机端口。沿用上游 MongoDB 配置，默认未强制鉴权，请勿将其他容器接入此网络。
- 录像位于 `data/mac/recordings`。如需外置盘，先停止服务，迁移录像，再将 `.env.mac.local` 的 `RECORDINGS_PATH` 改为 Docker Desktop 可共享的绝对路径，并确保磁盘已挂载。默认不自动删除录像。8 Mbps 约占 3.6 GB/小时。2 GiB 的播放缓存上限不限制录像大小。
- 在 `data/mac/m3u/epg/epg.xml` 放入 XMLTV，或在管理台配置 EPG 地址。空节目单会显示未来 24 小时没有节目。目录中的空 XML 仅用于初次启动，已有文件不会被改写。
- 端口冲突时修改对应 `.env.mac.local` 或 `.env.mac-demo.local` 的 `WEB_PORT`，重新运行启动命令。管理台仅在本机监听。不要把管理台或数据库直接发布到公网。
- Mac mini 用作家庭服务器时，请确认 Docker Desktop 在用户登录后启动，并按需配置接通电源时的系统睡眠。Mac 睡眠或 Docker Desktop 退出期间无法录像。脚本不会改变登录项或电源设置。
- 模型下载受限时，可先体验 Demo。仅需直播录像时，在首次启动前运行 `./mac.command config`，把正式配置的 `COMPOSE_PROFILES` 改成 `compact`、`WATCH_ENABLED` 改成 `0`，不启用转写任务。

### ARM64 直播域名解析

Mac 媒体服务默认使用 Debian 的 `/usr/bin/ffmpeg`。部分 ARM64 环境中，随 Python 包分发的 FFmpeg 无法解析直播域名，导致关注反复重试。升级旧镜像前请等待录制完成，再运行 `./mac.command build` 和 `./mac.command start`。如果自行指定 `FFMPEG_BIN`，请确认该路径在容器中可执行。
