# IPTVPilot Node CLI

Node.js 22+。独立版本，单个 npm 包提供 `iptv-pilot` 和 MCP stdio。运行时只用 Node 内置模块，安装 tarball 无需 TypeScript 或 Python。与 Python 客户端使用相同命令名，请在独立目录安装。

## 本地构建与验证

在 `cli-node/` 内执行，保留生成的 tarball 可使用最后一条命令。

```sh
npm ci
npm test
npm pack
```

`npm test` 会实际运行 npm pack（prepack 编译）、在临时目录离线安装 tarball、启动回环合成服务并验证安装后的命令和 MCP，最后清理临时目录。测试使用 manifest.fixture.json，它由 c711310 的 cli_api.manifest 以合成的 read、content、subscribe 权限生成，覆盖七项契约。运行测试无需服务端源码。使用本地 tarball 时，在目标目录执行 `npm install --offline /path/to/iptv-pilot-0.1.0.tgz`，从 `node_modules/.bin` 调用命令。

仓库联测在根目录执行 `python -m pip install -e ".[dev]"`，完成上述构建后运行 `python -m pytest -q cli-node/contract.py`。测试通过回环地址连接实际 FastAPI，动态加入和移除合成能力，验证 Pydantic 引用与可空联合。CI 用 PILOT_NODE_ENTRY 指向离线安装后的 dist/main.js。

## 使用

先从录像列表取得实际的 SUMMARY_ID 和 RECORDING_ID，分别设置为摘要和录像的 ID。

通过运行环境注入实例根地址 `IPTV_PILOT_URL` 和受限令牌 `IPTV_PILOT_TOKEN`。只使用必要权限，禁止传入管理令牌。仅 localhost、127.0.0.1 和 [::1] 可用 HTTP，拒绝重定向。此包只读取环境变量，不读取或保存 Python profile，也不提供本地配对。不要将令牌放入参数、日志或 MCP 配置示例。

```sh
iptv-pilot doctor --lang zh
iptv-pilot capabilities --json
iptv-pilot capabilities list --json
iptv-pilot capabilities describe channels.list --json
iptv-pilot channels list --limit 2 --offset 0 --json
iptv-pilot call channels.list --input '{"limit":2,"offset":0}' --json
iptv-pilot epg search Demo
iptv-pilot recordings list --status summarized
iptv-pilot summaries show "$SUMMARY_ID"
iptv-pilot transcripts show "$RECORDING_ID" --limit 5
iptv-pilot subscriptions preview --keyword Demo --no-push
```

`doctor` 和 `capabilities` 返回原 capabilities 数据。已有快捷命令直接用 22A 路由，旧服务无需 manifest。分页默认 limit 20、offset 0。使用响应的 next_offset 继续，null 表示结束。频道 items 含 channel_id 和 name。

新命令使用 /api/cli/v1 下的 GET /manifest（protocol_version 1）与 POST /call。describe 返回单项定义。call 接受能力 ID 和可选的 JSON 对象（默认 {}）。EPG 使用 q，录像列表可传 status，摘要和转录使用 id。订阅预览使用 keyword，强制 push_enabled 为 false。预览后须由管理员在受信环境检查并批准原计划，再执行 `iptv-pilot subscriptions apply --plan PLAN_ID` 或以 plan_id 调用 subscriptions.apply。客户端不批准计划，服务端校验审批、归属与有效期。

`--json` 在 stdout 输出一行，成功含 ok、data、request_id，失败含 ok、error（code、message、retryable）、request_id。退出码 0 成功，2 参数或配置，3 权限，4 能力或版本，5 连接或超时，6 接口错误。每次请求默认超时 10 秒，可用 --timeout 调整，最大 300 秒。

## 动态发现

裸命令 `capabilities` 保持 22A 格式。`capabilities list` 返回 v1 清单中的已授权可用项（data.protocol_version 和 data.capabilities）。例如服务端新增只读能力 guide.today 并声明 region 为必填字符串后，原安装包即可执行以下命令。

```sh
iptv-pilot capabilities describe guide.today --json
iptv-pilot call guide.today --input '{"region":"demo"}' --json
```

新 ID 必须是点分的小写名称，各段以字母开头，可含数字、下划线和短横线，总长不超过 128。未知能力仅接受 risk 和 scope 均为 read 且令牌具有 read 权限的条目。已知能力仍受本地权限和订阅审批约束。每次调用都重新获取清单，固定向 /call 提交 id 和 input，不执行清单中的地址或脚本。

重复或非法 ID、无效风险或权限值、异常 schema 会使整份清单失效。输入和输出 schema 根类型须为 object。客户端依据 properties、required、type 和数组 items 递归检查输入，拒绝未声明字段。类型可用 JSON 基础类型或类型数组。支持 Pydantic v2 生成的 anyOf（含 null 分支）及当前 schema 内的 #/$defs/名称 引用。拒绝外部、缺失或循环引用。每个 schema 最多访问 4096 个节点，最大深度 32，每个 anyOf 最多 32 个分支。每次输入校验最多访问 65536 个节点。其他业务约束由服务端校验。已知订阅必须标为 write，read 和 content 权限的能力必须标为 read，否则不列出且不可调用。

## MCP

仅支持本地 stdio，不监听端口，不提供远程 MCP URL。客户端 command 指向安装后的可执行文件，args 为 `["mcp","stdio"]`，通过进程环境传入只读令牌。使用按行分隔的 JSON-RPC，支持 initialize、ping、tools/list、tools/call。工具名称为能力 ID，参数为 input 对象。开放上述动态只读能力、频道、EPG、录像（read 权限）及摘要和转录（content 权限），调用时重新校验清单和参数。订阅预览和提交均不暴露。
