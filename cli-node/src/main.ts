#!/usr/bin/env node
import { parseArgs } from "node:util";
import { randomUUID } from "node:crypto";
import { Client, check, Failure, type Data } from "./client.js";
import { serve, version } from "./mcp.js";

const args = process.argv.slice(2);
const machine = args.includes("--json");
const zh =
  args.includes("--lang=zh") || args.some((x, i) => x === "--lang" && args[i + 1] === "zh");
let client: Client | undefined;

async function run() {
  if (args.length === 1 && args[0] === "--version") {
    console.log(version);
    return;
  }
  const { values, positionals: words } = parseArgs({
    args,
    allowPositionals: true,
    options: {
      json: { type: "boolean" },
      help: { type: "boolean", short: "h" },
      timeout: { type: "string" },
      lang: { type: "string" },
      limit: { type: "string" },
      offset: { type: "string" },
      status: { type: "string" },
      keyword: { type: "string" },
      "no-push": { type: "boolean" },
      plan: { type: "string" },
      input: { type: "string" },
    },
  });
  const { json, help, timeout, lang, ...flags } = values;
  check(!lang || ["en", "zh"].includes(lang));
  const seconds = Number(timeout ?? 10);
  check(seconds > 0 && seconds <= 300, 2, "invalid_timeout");
  if (help) {
    console.log(
      zh
        ? "用法：iptv-pilot 命令 [选项]，设置 IPTV_PILOT_URL 和受限 IPTV_PILOT_TOKEN"
        : "Usage: iptv-pilot COMMAND [options]. Set IPTV_PILOT_URL and restricted IPTV_PILOT_TOKEN",
    );
    console.log(
      "doctor | capabilities [list | describe ID] | call ID --input JSON | channels list\n" +
        "epg search TERM | recordings list [--status STATUS] | summaries show ID | transcripts show ID\n" +
        "subscriptions preview --keyword TERM [--no-push] | subscriptions apply --plan ID | mcp [stdio]\n" +
        "--version | --limit N --offset N --json --lang en|zh --timeout SECONDS",
    );
    return;
  }
  const [group, action, arg] = words;
  const id = group + "." + action;
  const allowed = (...keys: string[]) => check(Object.keys(flags).every((k) => keys.includes(k)));
  let execute: (c: Client) => Promise<Data>;
  if (group === "mcp") {
    allowed();
    check(words.length === 1 || (words.length === 2 && action === "stdio"));
    return serve(seconds);
  } else if (words.length === 1 && ["doctor", "capabilities"].includes(group)) {
    allowed();
    execute = (c) => c.capabilities();
  } else if (id === "capabilities.list" && words.length === 2) {
    allowed();
    execute = async (c) => ({ protocol_version: 1, capabilities: await c.manifest() });
  } else if (id === "capabilities.describe" && words.length === 3) {
    allowed();
    execute = (c) => c.describe(arg);
  } else if (group === "call" && words.length === 2) {
    allowed("input");
    const input = JSON.parse(flags.input ?? "{}");
    execute = (c) => c.call(action, input);
  } else {
    const input: Data = {};
    check(
      words.length === (["epg.search", "summaries.show", "transcripts.show"].includes(id) ? 3 : 2),
    );
    if (id === "subscriptions.preview") {
      allowed("keyword", "no-push");
      input.keyword = flags.keyword;
    } else if (id === "subscriptions.apply") {
      allowed("plan");
      input.plan_id = flags.plan;
    } else if (id === "summaries.show") {
      allowed();
      input.id = arg;
    } else {
      allowed("limit", "offset", ...(id === "recordings.list" ? ["status"] : []));
      check(["channels.list", "epg.search", "recordings.list", "transcripts.show"].includes(id));
      check([flags.limit, flags.offset].every((v) => v === undefined || /^\d+$/.test(v)));
      input.limit = Number(flags.limit ?? 20);
      input.offset = Number(flags.offset ?? 0);
      if (flags.status) input.status = flags.status;
      if (id === "epg.search") input.q = arg;
      if (id === "transcripts.show") input.id = arg;
    }
    execute = (c) => c.shortcut(id, input);
  }
  client = new Client(seconds);
  const data = await execute(client);
  console.log(
    machine
      ? JSON.stringify({ ok: true, data, request_id: client.requestId })
      : JSON.stringify(data, null, 2),
  );
}

run().catch((err) => {
  const e = err instanceof Failure ? err : new Failure(2, "invalid_arguments");
  const messages = zh
    ? [
        "",
        "",
        "请检查参数或环境变量",
        "请检查受限令牌和权限",
        "请检查接口版本和能力",
        "连接失败或超时",
        "接口请求失败",
      ]
    : [
        "",
        "",
        "Check arguments or environment",
        "Check restricted token and scopes",
        "Check API version and capabilities",
        "Connection failed or timed out",
        "API request failed",
      ];
  process.exitCode = e.status;
  (machine ? console.log : console.error)(
    JSON.stringify({
      ok: false,
      request_id: client?.requestId ?? randomUUID(),
      error: { code: e.code, message: messages[e.status], retryable: e.retryable },
    }),
  );
});
