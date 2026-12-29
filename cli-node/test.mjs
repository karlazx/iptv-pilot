import assert from "node:assert/strict";
import { spawn, execFileSync } from "node:child_process";
import { existsSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createServer } from "node:http";
import { once } from "node:events";

const dir = mkdtempSync(join(tmpdir(), "pilot-pack-"));
const token = "synthetic-test-only";
const commands = [
  "epg search",
  "recordings list",
  "transcripts show",
  "summaries show",
  "subscriptions preview",
  "subscriptions apply",
];
const caps = { version: 1, commands, scopes: ["read", "content", "subscribe"] };
const schema = { type: "object" };
const properties = {
  "channels list": { limit: "integer", offset: "integer" },
  "epg search": { q: "string", limit: "integer", offset: "integer" },
  "recordings list": { status: "string", limit: "integer", offset: "integer" },
  "summaries show": { id: "string" },
  "transcripts show": { id: "string", limit: "integer", offset: "integer" },
  "subscriptions preview": { keyword: "string", push_enabled: "boolean" },
  "subscriptions apply": { plan_id: "string" },
};
const capabilities = ["channels list", ...commands].map((cmd) => ({
  id: cmd.replace(" ", "."),
  description: cmd,
  inputSchema: {
    type: "object",
    properties: Object.fromEntries(
      Object.entries(properties[cmd]).map(([key, type]) => [key, { type }]),
    ),
  },
  outputSchema: schema,
  scope: cmd.startsWith("subscriptions") ? "subscribe" : cmd.endsWith("show") ? "content" : "read",
  risk: cmd.endsWith("apply") ? "write" : "read",
}));
const page = { items: [{ channel_id: "ch1", name: "Demo" }], next_offset: 2 };
const calls = [];
let legacy = true;
let redirect = false;
const server = createServer(async (req, res) => {
  assert.equal(req.headers.authorization, "Bearer " + token);
  assert.match(req.url, /^\/api\/cli\/v1\//);
  const path = req.url.slice("/api/cli/v1".length);
  let raw = "";
  for await (const chunk of req) raw += chunk;
  const body = raw && JSON.parse(raw);
  calls.push([path, body]);
  assert.equal(req.method, body ? "POST" : "GET");
  if (redirect) {
    res.writeHead(302, { Location: "/blocked" });
    return res.end();
  }
  if (path === "/manifest" && legacy) {
    res.statusCode = 404;
    return res.end();
  }
  if (path === "/subscriptions/apply" || body.id === "subscriptions.apply") {
    res.statusCode = 409;
    return res.end(
      JSON.stringify({ ok: false, error: { code: "approval_required", message: token } }),
    );
  }
  const data =
    path === "/capabilities"
      ? caps
      : path === "/manifest"
        ? { protocol_version: 1, capabilities }
        : { ...page, secret: token, echo: token };
  res.end(JSON.stringify({ ok: true, data, request_id: token }));
});

async function run(args, code = 0, stdin = "", url) {
  const proc = spawn(process.execPath, ["node_modules/iptv-pilot/dist/main.js", ...args], {
    cwd: dir,
    env: {
      ...process.env,
      IPTV_PILOT_TOKEN: token,
      IPTV_PILOT_URL: url ?? "http://127.0.0.1:" + server.address().port,
    },
  });
  let out = "",
    err = "";
  proc.stdout.setEncoding("utf8").on("data", (s) => (out += s));
  proc.stderr.on("data", (s) => (err += s));
  proc.stdin.end(stdin);
  assert.equal((await once(proc, "close"))[0], code);
  assert.equal(err, "");
  assert(!out.includes(token));
  return out
    .trim()
    .split("\n")
    .map((s) => JSON.parse(s));
}
async function cli(args, code = 0, url) {
  const [r] = await run(["--json", ...args], code, "", url);
  assert.equal(r.ok, code === 0);
  assert(r.request_id);
  return r.ok ? r.data : r.error;
}
try {
  const npm = (...args) =>
    execFileSync(process.execPath, [process.env.npm_execpath, ...args], { encoding: "utf8" });
  const packed = npm("pack", "--pack-destination", dir, "--silent").trim().split("\n").at(-1);
  npm(
    "install",
    "--prefix",
    dir,
    "--offline",
    "--ignore-scripts",
    "--no-audit",
    "--no-fund",
    join(dir, packed),
  );
  const bin = process.platform === "win32" ? "iptv-pilot.cmd" : "iptv-pilot";
  assert(existsSync(join(dir, "node_modules", ".bin", bin)));
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  assert.deepEqual(await cli(["doctor"]), caps);
  assert.deepEqual(await cli(["capabilities"]), caps);
  await cli(["doctor"], 2, "http://example.invalid");
  await cli(["channels", "list"], 4);
  for (const [args, path] of [
    [["epg", "search", "A B"], "/epg/search?limit=20&offset=0&q=A+B"],
    [["recordings", "list", "--status", "ready"], "/recordings?limit=20&offset=0&status=ready"],
    [["summaries", "show", "s"], "/summaries/s"],
    [["transcripts", "show", "r"], "/recordings/r/transcript?limit=20&offset=0"],
  ]) {
    await cli(args);
    assert.equal(calls.at(-1)[0], path);
  }
  await cli(["subscriptions", "preview", "--keyword", "Demo", "--no-push"]);
  assert.deepEqual(calls.at(-1), [
    "/subscriptions/preview",
    { keyword: "Demo", push_enabled: false },
  ]);
  assert.equal(
    (await cli(["subscriptions", "apply", "--plan", "p1"], 6)).code,
    "approval_required",
  );
  assert.deepEqual(calls.at(-1)[1], { plan_id: "p1" });
  legacy = false;
  assert.deepEqual(await cli(["capabilities", "describe", "channels.list"]), capabilities[0]);
  const result = await cli(["channels", "list", "--limit", "2"]);
  assert.deepEqual(result, { ...page, echo: "[redacted]" });
  assert.deepEqual(calls.at(-1), [
    "/call",
    { id: "channels.list", input: { limit: 2, offset: 0 } },
  ]);
  await cli(["call", "epg.search", "--input", '{"q":"Demo"}']);
  assert.deepEqual(calls.at(-1)[1], { id: "epg.search", input: { q: "Demo" } });
  await cli(["call", "subscriptions.apply", "--input", '{"plan_id":"p1"}'], 6);
  const count = calls.length;
  await cli(["call", "subscriptions.preview", "--input", '{"keyword":"x","push_enabled":true}'], 2);
  await cli(["channels", "list", "--limit", "0"], 2);
  await cli(["call", "unknown"], 2);
  assert.equal(calls.length, count);
  caps.scopes = ["read"];
  await cli(["call", "summaries.show", "--input", '{"id":"demo"}'], 3);
  caps.scopes = ["admin"];
  await cli(["doctor"], 3);
  caps.scopes = ["read", "content", "subscribe"];
  redirect = true;
  assert.equal((await cli(["doctor"], 4)).code, "redirect_blocked");
  redirect = false;
  // Change only the server after the original package has been installed.
  const future = {
    id: "guide.today",
    description: "Today's guide",
    scope: "read",
    risk: "read",
    inputSchema: {
      type: "object",
      required: ["region"],
      properties: {
        region: { type: "string" },
        slots: { type: "array", items: { type: "integer" } },
      },
    },
    outputSchema: schema,
  };
  const input = { region: "demo", slots: [1, 2] };
  capabilities.push(
    future,
    { ...future, id: "guide.update", risk: "write" },
    { ...future, id: "guide.private", scope: "content" },
  );
  const discovered = await cli(["capabilities", "list"]);
  assert.equal(discovered.protocol_version, 1);
  assert.deepEqual(discovered.capabilities, capabilities.slice(0, -2));
  assert.deepEqual(await cli(["capabilities", "describe", future.id]), future);
  await cli(["call", future.id, "--input", JSON.stringify(input)]);
  assert.deepEqual(calls.at(-1), ["/call", { id: future.id, input }]);
  calls.length = 0;
  for (const invalid of [
    {},
    { region: 1 },
    { ...input, extra: true },
    { ...input, slots: [1.5] },
  ]) {
    await cli(["call", future.id, "--input", JSON.stringify(invalid)], 2);
  }
  for (const id of ["guide.update", "guide.private", "guide.unlisted"]) {
    await cli(["call", id, "--input", JSON.stringify(input)], 4);
  }
  const summary = capabilities.find((c) => c.id === "summaries.show");
  summary.scope = "read";
  await cli(["call", "summaries.show", "--input", '{"id":"demo"}'], 4);
  summary.scope = "content";
  caps.scopes = ["content"];
  await cli(["call", future.id, "--input", JSON.stringify(input)], 3);
  caps.scopes = ["read", "content", "subscribe"];
  for (const malformed of [
    future,
    { ...future, id: "https://example.invalid" },
    { ...future, id: "guide.bad", risk: "other" },
    { ...future, id: "guide.bad", inputSchema: { type: "object", required: ["absent"] } },
    { ...future, id: "guide.bad", outputSchema: [] },
  ]) {
    capabilities.push(malformed);
    assert.equal(
      (await cli(["call", future.id, "--input", JSON.stringify(input)], 4)).code,
      "invalid_manifest",
    );
    capabilities.pop();
  }
  capabilities.push(future);
  const [badList, badCall] = await run(
    ["mcp"],
    0,
    ["tools/list", "tools/call"]
      .map((method, id) =>
        JSON.stringify({
          jsonrpc: "2.0",
          id,
          method,
          params: { name: future.id, arguments: input },
        }),
      )
      .join("\n"),
  );
  assert.equal(badList.error.message, "invalid_manifest");
  assert(badCall.result.isError);
  capabilities.pop();
  assert(!calls.some(([path]) => path === "/call"));
  capabilities.find((c) => c.id === "subscriptions.apply").risk = "read";
  capabilities[1].risk = "write";
  calls.length = 0;
  const lines = [
    ["initialize", { protocolVersion: "2025-06-18" }],
    ["notifications/initialized"],
    ["tools/list"],
    ["tools/call", { name: "channels.list" }],
    ["tools/call", { name: "subscriptions.apply", arguments: { plan_id: "p" } }],
    ["tools/call", { name: "subscriptions.preview", arguments: { keyword: "x" } }],
    ["tools/call", { name: future.id, arguments: input }],
    ["tools/call", { name: future.id, arguments: {} }],
    ["tools/call", { name: "guide.update", arguments: input }],
  ]
    .map(([method, params], i) =>
      JSON.stringify({ jsonrpc: "2.0", method, params, id: i === 1 ? undefined : i }),
    )
    .join("\n");
  const [init, list, read, write, preview, today, invalid, denied] = await run(
    ["mcp", "stdio"],
    0,
    lines,
  );
  assert.equal(init.result.protocolVersion, "2025-06-18");
  assert.deepEqual(
    list.result.tools.map((t) => t.name),
    ["channels.list", "recordings.list", "transcripts.show", "summaries.show", future.id],
  );
  assert.deepEqual(read.result.structuredContent.items, page.items);
  assert(write.result.isError && preview.result.isError);
  assert.deepEqual(today.result.structuredContent.items, page.items);
  assert(invalid.result.isError && denied.result.isError);
  assert.deepEqual(
    calls.filter(([path]) => path === "/call").map(([, body]) => body),
    [
      { id: "channels.list", input: {} },
      { id: future.id, input },
    ],
  );
  console.log("Isolated npm pack, CLI and MCP passed");
} finally {
  server.close();
  rmSync(dir, { recursive: true, force: true });
}
