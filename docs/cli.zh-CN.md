# IPTVPilot 命令行快速入门

[English](cli.md)

## [全站动作清单](cli-coverage.csv)

按 group 和 variant 筛选，在仓库根目录运行 `python -m pytest -q tests/test_cli_coverage.py`。按 Web 方法和路径核对处理函数，资料库类别与托管设置分区逐项展开。其余参数保留模板。summaries/latest、HLS index.m3u8 等固定路径与参数路由分别计入。

- **available** 表示 `/api/cli/v1` 提供部分能力。用 `iptv-pilot` 加 cli 列命令，按 minimum 列最小授权。搜索仅限节目单，录像列表不含资料库游标筛选，摘要与原文仅返回选定字段。关键词订阅须由管理员独立批准计划后才能创建。
- **gap** 表示暂无对应命令。**restricted** 标记当前命令未开放的管理、敏感配置或写操作。短横线表示无对应 CLI 授权。这是 CLI 分类，Web API 鉴权取决于 WEB_API_TOKEN，监看资源另验签名链接。
- **transport** 包括页面外壳、媒体和字幕传输。静态挂载、外部扩展与框架文档不计入核心。配对、诊断与能力查询使用独立 CLI 服务，令牌管理与计划审批归管理员。[部署](deploy.md)使用主机工具（含 `scripts/deploy.py`），不计作 Web 命令。

inventory 只核对注册与映射。附加测试标记对应 `tests/test_cli_client.py` 的合成请求，不代表完整 Web 行为已验证。

## 1. 在可信管理员终端配对

服务端设置 `CLI_API_ENABLED=1` 和高强度私密的 `WEB_API_TOKEN` 后重启，缺任一项接口均关闭。回环以外使用 HTTPS。两个终端均将 `IPTV_PILOT_URL` 设为实例根地址。仅可信管理终端加载管理密钥，绝不交给客户端或助手。

```bash
api="${IPTV_PILOT_URL%/}/api/cli/v1"
admin() {
  printf 'Authorization: Bearer %s\n' "${WEB_API_TOKEN:?}" |
    curl -fsS -H @- -H 'Content-Type: application/json' "$@"
}
admin -X POST "$api/tokens" -d '{"scopes":["read","content","subscribe"],"name":"demo"}'
```

保存 `data.id` 为 `TOKEN_ID` 以便撤销。仅将 `data.token` 安全注入独立客户端环境的 `IPTV_PILOT_TOKEN`，不要把响应贴进聊天或日志。按需缩减权限，列表用 `read`，摘要和原文加 `content`，订阅加 `subscribe`。受限令牌没有 Web 管理权限。

## 2. 选择客户端

两种客户端都安装 `iptv-pilot`，请隔离可执行文件路径。22A Python wheel 和六条原有命令继续可用。Node 版本独立维护于 `cli-node/package.json`。频道、能力发现和本地 MCP 需要 Node.js 22+ 与支持清单的服务端。

### Node 安装包与 Skill

从成功运行的 Node CLI artifacts 工作流下载构件，解开外层压缩包。在放有解压文件的空白安装目录中执行以下命令，按实际文件名替换示例版本 0.1.0。无需从注册表安装。

```sh
sha256sum -c iptv-pilot-0.1.0.tgz.sha256
sha256sum -c iptv-pilot-0.1.0-skill.zip.sha256
npm install --offline --ignore-scripts --no-audit ./iptv-pilot-0.1.0.tgz
export PATH="$PWD/node_modules/.bin:$PATH"
iptv-pilot --version
iptv-pilot doctor
iptv-pilot capabilities list --json
iptv-pilot capabilities describe channels.list --json
iptv-pilot channels list --limit 5 --json
iptv-pilot call channels.list --input '{"limit":5}' --json
```

将内层 Skill zip 导入兼容的加载器，或把其中的 `iptv-pilot/` 文件夹解压到本地技能目录。内容与仓库同源。可执行文件和受限环境变量需单独配置。使用本地 MCP 时，宿主的 command 指向已安装的可执行文件，args 设为 `["mcp","stdio"]`。宿主启动只读子进程，它连接实例的 HTTP API，不提供远程 MCP 地址。仅支持远程地址的宿主无法直接使用此方式。旧服务可继续使用六条原有快捷命令，无需清单。

### 用 Python 3.12+ 在仓库根目录安装

```bash
pip install ./cli
iptv-pilot doctor
iptv-pilot capabilities --json
```

先检查 `data.commands`、权限和时区。以下三条为合成示例，空列表也属正常。

```bash
iptv-pilot epg search "海湾观察" --lang zh
iptv-pilot recordings list --limit 3 --offset 0 --json
iptv-pilot subscriptions preview --keyword "海湾观察" --no-push --json
```

用 `--offset` 传入 `data.next_offset` 直到为空。用摘要 ID 运行 `iptv-pilot summaries show ID`，用录制 ID 运行 `iptv-pilot transcripts show ID`。可用 `--lang zh` 或 `--lang en` 切换语言。

## 3. 独立核实并批准

将预览的 `data.plan_id` 交给管理员，设为 `PLAN_ID`。在可信终端直接获取计划。

```bash
admin "$api/plans/${PLAN_ID:?}"
```

关闭推送后，持续订阅仍可跨频道录制未来匹配的节目。检查转写、模型费用风险及令牌 ID。亲自核实完整参数、录制和推送副作用、有效期、预览匹配及截断标记，不依赖助手转述。不明确或过期就停止。仅在独立确认无误后另行执行。

```bash
admin -X POST "$api/plans/$PLAN_ID/approve" -d '{}'
```

客户端使用同一已批准的计划 ID。重复提交同一计划返回同一订阅 ID。

```bash
iptv-pilot subscriptions apply --plan "${PLAN_ID:?}" --json
```

如需撤销客户端令牌，回到可信管理终端执行。

```bash
admin -X DELETE "$api/tokens/${TOKEN_ID:?}"
```

## 本地助手接入提示

将[技能目录](../skills/iptv-pilot/)导入本地技能加载器，可复制以下提示。

> 使用 iptv-pilot 和已配置的受限令牌。检查能力，搜索海湾观察，预览关闭推送的订阅。给我计划 ID 后停止，等待管理员独立批准和我的明确执行指令。不要索取或展示密钥。

## 服务端能力发现

在 `/api/cli/v1` 下使用配对取得的客户端 Bearer 令牌。原有 `GET /capabilities` 继续列出旧命令。清单的 `capability` 列对应服务端调用 ID。**node-only** 表示仅 Node 客户端提供该快捷命令，对应测试见 `tests/test_cli_api.py`。

`GET /manifest` 返回 `data.protocol_version = 1` 和按当前权限过滤的 `data.capabilities`。每项含 `id`、`description`、`scope`、`risk`、`inputSchema`、`outputSchema`，后两项分别描述输入对象和成功响应的 data。向 `POST /call` 发送 JSON，例如 `{"id":"channels.list","input":{"limit":20,"offset":0}}`。只接受已注册的 ID 和声明的字段。错误沿用 `ok:false` 信封，每次调用重新检查令牌和权限。

| 权限 | ID | 输入与结果 |
|---|---|---|
| read | channels.list | 按频道 ID 排序的已启用频道，仅含 channel_id 与显示名 name |
| read | epg.search | 必填 `q`，返回匹配节目 |
| read | recordings.list | 可选 `status`，返回录像元数据 |
| content | summaries.show | 摘要 `id`，返回当前摘要与证据 |
| content | transcripts.show | 录像 `id`，返回转录片段 |
| subscribe | subscriptions.preview | `{"keyword":"Demo","push_enabled":false}`，返回临时计划和影响 |
| subscribe | subscriptions.apply | 已批准的 `plan_id`，返回订阅 ID |

列表、搜索和转录可传整数 `limit`（1–100，默认 20）和 `offset`（0–100000，默认 0）。读取 `data.items`，按 `data.next_offset` 翻页，直到其为 null。预览会保存有效期十分钟的计划，因此两项订阅操作均标记为 write。推送默认关闭。管理员独立核对并批准后，用原客户端令牌提交，有效期内重复提交返回同一回执。其余能力标记为 read。此接口不提供管理操作或任意路径转发。
