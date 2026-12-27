# 极简安装指南（无需 Git / 手填 `.env` / 本地编译）

面向兼容 Docker 的单机主机，解压版本化安装包后即可通过双击或一条命令启动 IPTVPilot 预构建镜像（`ghcr.io/karlazx/iptv-pilot`），**不需要安装 Git、不需要手写 `.env`、也不需要在本机编译 Docker 镜像**。

> **语言说明**：本页提供简体中文版本；English version: [portable-install.en.md](portable-install.en.md)。

## 1. 下载与快速启动

从 GitHub Release 下载对应版本的 `iptv-pilot-portable-<版本>.tar.gz`（或 `.zip`）与 `SHA256SUMS.txt` 并校验后解压：

- **Apple Silicon macOS（第一批）**：双击目录内 `mac.command`，或在终端执行 `./iptv-pilot.sh start --open`。
- **Linux x86-64（第一批）**：在终端执行 `./iptv-pilot.sh start`。
- **隔离体验版（Demo）**：`./iptv-pilot.sh demo start`（独立项目名、独立命名卷与端口 `http://127.0.0.1:5191/`，不下载模型、不污染正式数据）。

## 2. 运行模式与安全默认

| 模式 | 默认用途 | 关键默认值 | 模型下载 / 重编码 |
| --- | --- | --- | --- |
| `demo` | 隔离体验内置无版权合成流 | 独立项目 `iptv-pilot-portable-demo`、独立卷、`127.0.0.1:5191` | 无模型下载 / 关闭 |
| `lite`（默认） | 单路直播录制与 7 天回看 | `COMPOSE_PROFILES=compact`、`RECORDING_CONCURRENCY=1`、`RECORDING_ENCODE_ENABLED=false`、`ASR_BACKEND=mock`、`WATCH_ENABLED=0` | 无模型下载 / 关闭 |
| `smart`（按需升级） | 本地 CPU `SenseVoiceSmall INT8` 转写与关注 | `COMPOSE_PROFILES=compact,ai`、`ASR_BACKEND=sherpa_sensevoice`、`ASR_CPU_THREADS=2`、`WATCH_ENABLED=1` | 首次按需下载 / 关闭重编码 |

默认安全边界：

- 管理台端口默认严格绑定回环地址（正式版 `127.0.0.1:5190`，Demo `127.0.0.1:5191`）。
- MongoDB 仅在容器内部网络可达，**不向宿主机发布端口**，并使用命名卷 `portable-db` 持久化。
- 首次运行自动以 `umask 077`（`chmod 600`）生成 48 位随机 `IPTV_DB_PASSWORD` 并同步写入 `.env.portable.local`。

## 3. 日常运维命令

| 命令 | 说明 |
| --- | --- |
| `./iptv-pilot.sh preflight` | 预检 Docker、Compose `>= 2.24.4`、系统/架构、MongoDB 8.2 指令集（x86-64 AVX / ARM64）、存储目录可写性、端口冲突、磁盘剩余空间与 2C/4GiB 试验档提示 |
| `./iptv-pilot.sh config` | 初始化配置文件（`chmod 600`），校验并输出服务列表（不泄露凭据） |
| `./iptv-pilot.sh start [--open]` | 预检后按需拉取预构建 GHCR 镜像并启动，等待健康检查通过 |
| `./iptv-pilot.sh stop` | 仅停止容器，**保留全部录像与数据库卷** |
| `./iptv-pilot.sh status` | 查看当前模式、镜像版本、回环地址、健康状态、容器状态与存储占用 |
| `./iptv-pilot.sh diagnose` | 导出**脱敏诊断报告**（自动抹除密码、Token、API Key、SMTP 凭据及带凭据/签名参数的 URL） |
| `./iptv-pilot.sh enable-smart` | 从 `lite` 按需平滑升级至 `smart`（保存回退快照、拉取 `-ai` 镜像并下载 SenseVoice 模型） |
| `./iptv-pilot.sh disable-smart` | 从 `smart` 退回 `lite` 并保留数据 |
| `./iptv-pilot.sh backup` | 快照当前配置与 manifest，并调用 `backup` 容器生成 MongoDB `.archive.gz` 归档 |
| `./iptv-pilot.sh upgrade <版本>` | 校验语义化版本、自动快照与备份、更新镜像标签、拉取并健康检查 |
| `./iptv-pilot.sh rollback [快照名]` | 恢复历史配置快照与旧镜像标签，并打印对应 `mongorestore` 手工恢复命令（绝不自动删库） |

## 4. 设备能力矩阵

| 批次 | 平台 / 规格 | 镜像变体 | 状态 |
| --- | --- | --- | --- |
| **第一批（当前目标）** | Linux x86-64（Docker Engine + AVX CPU） | 通用 `app` / `ai`（`linux/amd64`） | **已适配安装与预检逻辑；实机运行待验** |
| **第一批（当前目标）** | Apple Silicon macOS（Docker Desktop） | 通用 `app` / `ai`（`linux/arm64`） | **已适配双架构构建与启动入口；实机运行待验** |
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
| Shell 语法（LF、`bash -n`）与预检逻辑（AVX/Compose/磁盘/端口/2C4G） | **已验（模拟探针）** | `tests/test_portable_install.py` 在 Git Bash + 桩 `docker`/`curl` 下验证 |
| 脱敏诊断（密码/Token/SMTP/URL 参数抹除） | **已验（模拟日志）** | `tests/test_portable_install.py` 断言生成报告零敏感值残留 |
| `lite` / `demo` / `enable-smart` / `stop` / `backup` / `upgrade` / `rollback` 状态机 | **已验（桩 CLI）** | `tests/test_portable_install.py` 验证参数与回退快照流程 |
| 真实 Docker Compose 解析与镜像构建（Linux x86-64 CI） | **待 CI** | 已加入 `.github/workflows/ci.yml` |
| `linux/amd64,linux/arm64` 多架构 GHCR 镜像实际推送与拉取 | **待验** | 需正式发版触发 `.github/workflows/release.yml` 后实测 |
| Linux x86-64 与 Apple Silicon 实机 30 分钟连续录制、回看、重启恢复 | **待验** | 当前开发主机无 Docker 环境，尚未实机跑通 |
| 真实容器跨版本 `upgrade` 与 `rollback`（含数据库归档恢复演练） | **待验** | 需在具备 Docker 与真实镜像的目标主机上完成验收 |

## 与 PR #95 源码构建入口的关系

仓库根目录的 `mac.command` 保留 PR #95 的 Apple Silicon 源码构建行为（见 [docs/macos.md](macos.md)）；当它位于版本化安装包内（同级存在 `.portable-manifest.json` 与 `iptv-pilot.sh`）时，会自动委托给 `iptv-pilot.sh` 拉取预构建镜像启动，避免本地编译。
