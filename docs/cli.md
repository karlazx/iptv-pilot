# IPTVPilot CLI quick start

[中文](cli.zh-CN.md)

## [Web action inventory](cli-coverage.csv)

Filter by group and variant. Run `python -m pytest -q tests/test_cli_coverage.py` from the root. Each row tracks a Web handler by method and path. Library kinds and managed sections expand separately. Other placeholders represent IDs or files. Static matches such as summaries/latest and HLS index.m3u8 retain their own rows alongside parameterized routes.

- **available** means a limited counterpart under `/api/cli/v1`. Use `iptv-pilot` plus the CLI column with the indicated minimum scope. Search covers EPG only. Recording lists omit library cursor filters. Content reads expose selected fields. Keyword subscription creation requires an independently approved plan.
- **gap** has no matching command. **restricted** flags administration, sensitive configuration or mutations excluded from current commands. A dash grants no CLI access. This review classification describes CLI scope only. Web API protection depends on WEB_API_TOKEN. Watch assets require signed links.
- **transport** covers the UI shell and media delivery including subtitles. Static mounts, external extensions and framework docs are outside the core count. Pairing, doctor and capabilities use the separate CLI service. Token management and plan review belong to administrators. Deployment uses [host tooling](deploy.md) including `scripts/deploy.py`, outside Web coverage.

The inventory test checks registration and mappings. Additional markers refer to synthetic client requests in `tests/test_cli_client.py`. They do not certify full Web behavior.

## 1. Pair on a trusted administrator terminal

Set `CLI_API_ENABLED=1` and a strong, private `WEB_API_TOKEN` on the server and restart it. The API stays closed if either is missing. Use HTTPS outside loopback. Set `IPTV_PILOT_URL` to the instance root in both terminals. Only the trusted terminal may load the administrator secret. Never share it with the client or assistant.

```bash
api="${IPTV_PILOT_URL%/}/api/cli/v1"
admin() {
  printf 'Authorization: Bearer %s\n' "${WEB_API_TOKEN:?}" |
    curl -fsS -H @- -H 'Content-Type: application/json' "$@"
}
admin -X POST "$api/tokens" -d '{"scopes":["read","content","subscribe"],"name":"demo"}'
```

Keep `data.id` as `TOKEN_ID` for revocation. Privately provision only `data.token` as `IPTV_PILOT_TOKEN` in the separate client environment. Keep responses out of chat and logs. Request only needed scopes. Use `read` for listings, add `content` for summaries and transcripts and `subscribe` for subscriptions. Restricted tokens grant no Web administration rights.

## 2. Choose one client

Both clients install `iptv-pilot`. Keep their executable paths separate. The 22A Python wheel and six legacy commands remain available. Node has its own version in `cli-node/package.json`. For channels, discovery and local MCP, use Node.js 22+ with a manifest-enabled server.

### Node tarball and Skill

Download the Node CLI artifacts from a successful Actions run and unpack the outer archive. In a fresh directory with the extracted files, use the version in the filenames (0.1.0 below). No registry installation is required.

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

Import the inner Skill zip with a compatible loader, or extract its `iptv-pilot/` folder into the local skills directory. It contains the same instructions as the repository. Configure the executable and restricted environment separately. For local MCP, set the host command to the installed executable and arguments to `["mcp","stdio"]`. The host starts a read-only subprocess. It connects to the instance HTTP API and exposes no remote MCP endpoint. Remote-only hosts cannot use this transport directly. Legacy servers support the six shortcuts without discovery.

### Python 3.12+ from the repository root

```bash
pip install ./cli
iptv-pilot doctor
iptv-pilot capabilities --json
```

Check `data.commands`, scopes and timezone first. Try these three synthetic requests. Empty lists are valid.

```bash
iptv-pilot epg search "Bay Watchlist" --lang en
iptv-pilot recordings list --limit 3 --offset 0 --json
iptv-pilot subscriptions preview --keyword "Bay Watchlist" --no-push --json
```

Follow `data.next_offset` with `--offset` until null. For content use `iptv-pilot summaries show ID` with a summary ID or `iptv-pilot transcripts show ID` with a recording ID. Switch language with `--lang en` or `--lang zh`.

## 3. Review and approve independently

Pass only the preview’s `data.plan_id` to the administrator. Set `PLAN_ID` to that ID. On the trusted terminal fetch the plan directly.

```bash
admin "$api/plans/${PLAN_ID:?}"
```

This continuous subscription can record future matches across channels even with push off. Check ASR and possible model costs. Verify the token ID. Inspect all parameters, recording and push effects, expiry, matches and truncation directly. Never rely on an assistant’s account. Stop if unclear or expired. Only after independent confirmation run this separate command.

```bash
admin -X POST "$api/plans/$PLAN_ID/approve" -d '{}'
```

On the client, use the same approved ID. Replaying the same plan returns the same subscription ID.

```bash
iptv-pilot subscriptions apply --plan "${PLAN_ID:?}" --json
```

To revoke the client token, return to the trusted terminal.

```bash
admin -X DELETE "$api/tokens/${TOKEN_ID:?}"
```

## Local assistant prompt

Import the [skill directory](../skills/iptv-pilot/) into your local skill loader and copy this prompt.

> Use iptv-pilot with the configured restricted token. Check capabilities, search for Bay Watchlist and preview a subscription with push off. Stop and give me the plan ID. Wait for my explicit instruction after independent administrator approval. Never request or display secrets.

## Server capability discovery

Use the paired client bearer token under `/api/cli/v1`. The original `GET /capabilities` lists legacy commands. The inventory's `capability` column identifies server calls. **node-only** marks a shortcut supplied by the Node client only. Its test lives in `tests/test_cli_api.py`.

`GET /manifest` returns `data.protocol_version = 1` and `data.capabilities`, filtered by the current scopes. Each entry has `id`, `description`, `scope`, `risk`, `inputSchema` and `outputSchema`. The schemas describe the input object and successful response data. Send JSON to `POST /call`, for example `{"id":"channels.list","input":{"limit":20,"offset":0}}`. Only registered IDs and declared fields are accepted. Errors keep the existing `ok:false` envelope. Each call rechecks the token and scope.

| Scope | ID | Input and result |
|---|---|---|
| read | channels.list | Enabled channels ordered by channel ID, with only channel_id and display name (`name`) |
| read | epg.search | Required `q`, matching programs |
| read | recordings.list | Optional `status`, recording metadata |
| content | summaries.show | Summary `id`, current summary and evidence |
| content | transcripts.show | Recording `id`, transcript segments |
| subscribe | subscriptions.preview | `{"keyword":"Demo","push_enabled":false}`, temporary plan and effects |
| subscribe | subscriptions.apply | Approved `plan_id`, subscription ID |

Lists, search and transcript accept optional integer `limit` (1–100, default 20) and `offset` (0–100000, default 0). Read `data.items` and use `data.next_offset` until null. Both subscription operations carry write risk because preview stores a ten-minute plan. Push defaults to off. Have an administrator review and approve the plan separately before applying with the same client token. Repeating apply during validity returns the same receipt. All other entries carry read risk. Administration and arbitrary paths are unavailable through this interface.
