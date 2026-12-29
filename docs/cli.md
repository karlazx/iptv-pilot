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

## 2. Install from the repository root with Python 3.12+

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
