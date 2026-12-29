# IPTVPilot 命令行快速入门

[English](cli.md)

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

## 2. 用 Python 3.12+ 在仓库根目录安装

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
