# 极简安装指南（无需 Git / 手填 `.env` / 本地编译）

面向兼容 Docker 的单机主机，解压版本化安装包后即可通过双击或一条命令启动 IPTVPilot 预构建镜像（`ghcr.io/karlazx/iptv-pilot`），**不需要安装 Git、不需要手写 `.env`、也不需要在本机编译 Docker 镜像**。

> **语言说明**：本页提供简体中文版本；English version: [portable-install.en.md](portable-install.en.md)。启动器 `iptv-pilot.sh` 会自动跟随系统语言（`LANG` / `LC_ALL` / `AppleLocale`）输出简体中文或英文提示，也可通过 `--lang zh` 或 `--lang en` 显式切换。

## 1. 下载与快速启动

从 GitHub Release 下载对应版本的 `iptv-pilot-portable-<版本>.tar.gz`（或 `.zip`）与 `SHA256SUMS.txt` 并校验后解压：

- **Apple Silicon macOS（第一批）**：双击目录内 `mac.command`，或在终端执行 `./iptv-pilot.sh start --open`（自动强制 `DOCKER_DEFAULT_PLATFORM=linux/arm64` 并校验本地/拉取镜像均为 `linux/arm64`）。
- **Linux x86-64（第一批）**：在终端执行 `./iptv-pilot.sh start`。
- **隔离体验版（Demo）**：`./iptv-pilot.sh --lang zh demo start`（独立项目 `iptv-pilot-portable-demo`、独立命名卷、`COMPOSE_PROFILES=compact` 启用 `background` 调度、回环 `http://127.0.0.1:5191/`，不下载模型、不污染正式数据）。
  启动器语言仅在首次生成 Demo 配置时决定样例语言。要单独选择，请先运行 `./iptv-pilot.sh --lang zh demo config`，首次启动前在 `.env.portable-demo.local` 中设置 `DEMO_LOCALE=zh-CN` 或 `en`。之后切换提示语言会保留配置和数据，旧配置缺少此项时仍默认中文。
  重复运行 `scripts.demo_seed` 只补齐缺失记录，保留已编辑的设置和书签。未指定 `--skip-media` 时也会补生成缺失的合成媒体。显式使用 `--reset` 会删除并重建带 Demo 标记的记录，其中的编辑将丢失。无 Demo 标记的同键记录会保留。

## 2. 运行模式与安全默认

| 模式 | 默认用途 | 关键默认值 | 模型下载 / 重编码 |
| --- | --- | --- | --- |
| `demo` | 隔离体验内置无版权合成流 | 独立项目 `iptv-pilot-portable-demo`、独立卷、`COMPOSE_PROFILES=compact`（含 `background` 调度）、`127.0.0.1:5191` | 无模型下载 / 关闭 |
| `lite`（默认） | 单路直播录制与 7 天回看 | `COMPOSE_PROFILES=compact`、`RECORDING_CONCURRENCY=1`、`RECORDING_ENCODE_ENABLED=false`、`ASR_BACKEND=mock`、`WATCH_ENABLED=0` | 无模型下载 / 关闭 |
| `smart`（按需升级） | 本地 CPU `SenseVoiceSmall INT8` 转写与关注 | `COMPOSE_PROFILES=compact,ai`、`ASR_BACKEND=sherpa_sensevoice`、`ASR_CPU_THREADS=2`、`WATCH_ENABLED=1` | 首次按需下载 / 关闭重编码 |

默认安全边界：

- 管理台端口默认严格绑定回环地址（正式版 `127.0.0.1:5190`，Demo `127.0.0.1:5191`）。
- MongoDB 仅在容器内部网络可达，**不向宿主机发布端口**，并使用命名卷 `portable-db` 持久化。
- 首次运行自动以 `umask 077`（`chmod 600`）生成 48 位随机 `IPTV_DB_PASSWORD` 并写入 `.env.portable.local`。
- 启动器会自动校验 `--mode` 与已保存配置是否一致（不匹配时拒绝静默覆盖，提示改用 `enable-smart` / `disable-smart`）。
- 存储路径保护：首次初始化写入 `.iptv-storage-marker` 并在 `env` 记录 `STORAGE_INIT=1`；若自定义目录不存在、外置盘掉线或挂载点标记丢失，启动器拒绝自动 `mkdir`，防止落到系统盘。

## 3. 日常运维与安全升级命令

| 命令 | 说明 |
| --- | --- |
| `./iptv-pilot.sh [--lang zh\|en] preflight` | 预检 Docker、Compose `>= 2.24.4`、系统/架构、单次 `awk` AVX 检测（无 `SIGPIPE` 误判）、存储挂载与标记、本地镜像平台（Apple Silicon 强制 `linux/arm64`）、端口、空间与 2C/4GiB 试验档提示 |
| `./iptv-pilot.sh config` | 初始化配置文件（`chmod 600`），校验并输出服务列表（不泄露凭据） |
| `./iptv-pilot.sh start [--open]` | 预检后按需拉取预构建镜像、校验目标平台并启动，等待健康检查通过 |
| `./iptv-pilot.sh stop` | 仅停止容器，**保留全部录像与数据库卷** |
| `./iptv-pilot.sh status` | 查看已保存的真实模式、镜像版本、回环地址、健康状态与容器状态 |
| `./iptv-pilot.sh diagnose [--lang zh\|en]` | 导出**白名单优先脱敏诊断报告**：仅输出安全配置白名单项、敏感/源项 `<set>/<unset>` 与脱敏异常/告警日志摘要（移除全部 URL、主机名、路径、非回环 IP 与凭据），并附常见故障与排查建议；数据盘不可用时写入安装包 `diagnostics/`，不盲目 `mkdir` |
| `./iptv-pilot.sh enable-smart [--allow-low-spec]` | 先在临时 staging 配置中校验、`pull asr`、平台校验并下载 SenseVoice 模型；**全部成功后才切换正式配置**，失败保持 `lite` 不变 |
| `./iptv-pilot.sh disable-smart` | 先明确停止并复核 `asr` 已停机（失败直接中止，不吞错误），再切回 `lite` 并保留数据 |
| `./iptv-pilot.sh backup` | 生成快照并通过 `backup` 容器创建归档，将确切归档名与 SHA-256 绑定写入快照 `backup.meta` |
| `./iptv-pilot.sh upgrade <版本> [--skip-backup] [--confirm-downgrade] [--confirm-db-downgrade]` | 先检查**在途/即将开始的录制**与**降级兼容性**，再快照与备份；在 staging 配置中拉取并校验镜像平台全部成功后才切换正式配置，失败保持旧配置 |
| `./iptv-pilot.sh rollback [快照名] [--confirm-downgrade] [--confirm-db-downgrade]` | 先检查在途录制与版本/数据库兼容性（未知兼容性需显式确认）；目标无 `ai` 时先停并复核 `asr`；仅读取该快照绑定的 `backup.meta`（`--skip-backup` 不关联任何归档），提供在挂载了 `/data/backup` 的 `backup` 容器内执行 `sha256sum` 与 `--dryRun` 的安全只读核对命令，**绝不推荐 `--drop` 或猜测 `latest` 归档** |

## 4. 设备能力矩阵

| 批次 | 平台 / 规格 | 镜像变体 | 状态 |
| --- | --- | --- | --- |
| **第一批（当前目标）** | Linux x86-64（Docker Engine + AVX CPU） | 通用 `app` / `ai`（`linux/amd64`） | **已适配安装与预检逻辑；实机运行待验** |
| **第一批（当前目标）** | Apple Silicon macOS（Docker Desktop） | 通用 `app` / `ai`（`linux/arm64`） | **已适配双架构构建、平台强制校验与启动入口；实机运行待验** |
| **高级独立变体** | Intel 核显主机（OpenVINO / VAAPI） | `live-normalizer` / `asr-intel`（**仅 `linux/amd64`**） | 与通用镜像分离，按需叠加 `docker-compose.asr-intel.yml` / `docker-compose.encoder-vaapi.yml` |
| **第二批（规划中）** | Windows 家用（WSL2 + Docker Desktop） | 通用 `app` / `ai` | **第二批（待验）** |
| **第二批（规划中）** | Linux ARM64（开发板 / ARM NAS） | 通用 `app` / `ai`（`linux/arm64`） | **第二批（待验）** |
| **第二批（规划中）** | 云端可达 HTTP/HLS 单机 | 通用 `app` / `ai` | **第二批（待验）** |
| **试验档** | 2 核 / 4 GiB RAM | 仅 `lite` 单路录制与回看 | **仅试验档**（`smart` 模式默认拦截，需显式 `--allow-low-spec`） |

## 5. 验证证据状态（严格区分已验与待验）

> **诚实标注原则**：配置解析与 Mock 单元测试**不能**冒充实机连续录制、回看、重启或升级回退验证。

| 检查项 | 当前状态 | 证据说明 |
| --- | --- | --- |
| 安装包打包、SHA-256 校验与篡改检测 | **已验** | `scripts/package_portable.py` 与 `tests/test_portable_install.py` |
| LF 行尾、`bash -n`、12,000 行 cpuinfo AVX 单次扫描、双语诊断与排查建议 | **已验（合成探针）** | `tests/test_portable_install.py`（Git Bash + 桩 `docker`/`curl`） |
| 存储挂载丢失/未授权目录防 `mkdir` 保护 | **已验（合成目录）** | `tests/test_portable_install.py` |
| 白名单脱敏诊断（移除 URL/主机名/路径/非回环 IP/带前缀密钥/非白名单环境变量） | **已验（合成日志与配置）** | `tests/test_portable_install.py` |
| 事务式 `enable-smart` / `upgrade`、在途录制拦截、降级确认、严停 `asr`、绑定归档回退、Apple Silicon 架构校验 | **已验（桩 CLI）** | `tests/test_portable_install.py` |
| 真实 Docker Compose 解析（含 Demo `compact`/`background`）与打包 | **待 CI** | 已加入 `.github/workflows/ci.yml` |
| `linux/amd64,linux/arm64` 多架构 GHCR 镜像实际推送与拉取 | **待验** | 需正式发版触发 `.github/workflows/release.yml` 后实测 |
| Linux x86-64 与 Apple Silicon 实机 30 分钟连续录制、回看、重启恢复 | **待验** | 当前开发主机无 Docker 与 Apple Silicon 环境 |
| 真实容器跨版本 `upgrade` 与 `rollback`（含 `backup` 容器 `--dryRun` 演练） | **待验** | 需在具备 Docker 与真实镜像的目标主机上完成验收 |

## 与 PR #95 源码构建入口的关系

仓库根目录的 `mac.command` 保留 PR #95 的 Apple Silicon 源码构建行为（见 [docs/macos.md](macos.md)）；当它位于版本化安装包内（同级存在 `.portable-manifest.json` 与 `iptv-pilot.sh`）时，会自动委托给 `iptv-pilot.sh` 拉取预构建镜像启动，避免本地编译。
