import { randomUUID } from "node:crypto";

export class Failure extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    readonly retryable = false,
  ) {
    super(code);
  }
}

export function check(
  condition: unknown,
  status = 2,
  code = "invalid_arguments",
): asserts condition {
  if (!condition) throw new Failure(status, code);
}

export type Data = Record<string, any>;
export const object = (x: unknown): x is Data => !!x && typeof x === "object" && !Array.isArray(x);
const page = ["limit", "offset"];
const definitions = new Map<string, [string, string[], string[]]>([
  ["channels.list", ["read", page, []]],
  ["epg.search", ["read", [...page, "q"], ["q"]]],
  ["recordings.list", ["read", [...page, "status"], []]],
  ["summaries.show", ["content", ["id"], ["id"]]],
  ["transcripts.show", ["content", [...page, "id"], ["id"]]],
  ["subscriptions.preview", ["subscribe", ["keyword", "push_enabled"], ["keyword"]]],
  ["subscriptions.apply", ["subscribe", ["plan_id"], ["plan_id"]]],
]);

function validate(id: string, input: Data) {
  const def = definitions.get(id);
  check(def && object(input));
  const [scope, fields, required] = def;
  check(required.every((k) => Object.hasOwn(input, k)));
  for (const [key, value] of Object.entries(input)) {
    check(fields.includes(key));
    if (page.includes(key))
      check(Number.isSafeInteger(value) && value >= (key === "limit" ? 1 : 0));
    else if (key === "push_enabled") check(value === false);
    else {
      check(typeof value === "string" && value.trim());
      if (key.endsWith("id")) check(/^[\w-][\w.-]*$/.test(value), 2, "invalid_id");
    }
  }
  if (id === "subscriptions.preview") input.push_enabled = false;
  return scope;
}

export function sanitize(x: any, token: string): any {
  if (typeof x === "string") return x.replaceAll(token, "[redacted]");
  if (Array.isArray(x)) return x.map((v) => sanitize(v, token));
  if (!object(x)) return x;
  return Object.fromEntries(
    Object.entries(x)
      .filter(([k]) => !/token|authorization|password|secret|cookie/i.test(k))
      .map(([k, v]) => [sanitize(k, token), sanitize(v, token)]),
  );
}

export class Client {
  requestId: string = randomUUID();
  private readonly url: URL;
  private readonly token: string;
  constructor(private timeout: number) {
    const { IPTV_PILOT_URL: url, IPTV_PILOT_TOKEN: token } = process.env;
    check(token && /^[A-Za-z0-9._~+/-]+=*$/.test(token), 2, "invalid_token");
    check(
      url && /^https?:\/\/[^\\/?#@\s\x00-\x1f]+\/?$/i.test(url) && URL.canParse(url),
      2,
      "invalid_url",
    );
    this.url = new URL(url);
    check(
      this.url.port !== "0" &&
        (this.url.protocol === "https:" ||
          ["localhost", "127.0.0.1", "[::1]"].includes(this.url.hostname)),
      2,
      "invalid_url",
    );
    this.token = token;
  }

  private async request(path: string, body?: Data): Promise<Data> {
    this.requestId = randomUUID();
    const identifier = (s: unknown, fallback: string) =>
      typeof s === "string" && /^[\w.:-]{1,128}$/.test(s) && !s.includes(this.token) ? s : fallback;
    const safe = !body || path === "/subscriptions/apply" || body.id === "subscriptions.apply";
    const signal = AbortSignal.timeout(Math.ceil(this.timeout * 1000));
    try {
      const res = await fetch(this.url.origin + "/api/cli/v1" + path, {
        method: body ? "POST" : "GET",
        redirect: "manual",
        signal,
        headers: {
          Authorization: "Bearer " + this.token,
          "X-Request-ID": this.requestId,
          Accept: "application/json",
          "Content-Type": "application/json",
        },
        body: JSON.stringify(body),
      });
      this.requestId = identifier(res.headers.get("x-request-id"), this.requestId);
      check(res.status < 300 || res.status >= 400, 4, "redirect_blocked");
      const chunks: Buffer[] = [];
      let bytes = 0;
      if (res.body)
        for await (const chunk of res.body) {
          bytes += chunk.length;
          check(bytes <= 8388608, 4, "unsupported_api");
          chunks.push(Buffer.from(chunk));
        }
      let obj: Data = {};
      try {
        const parsed = JSON.parse(Buffer.concat(chunks).toString());
        if (object(parsed)) obj = parsed;
      } catch {
        /* Preserve HTTP status for non-JSON errors. */
      }
      this.requestId = identifier(obj.request_id ?? obj.error?.request_id, this.requestId);
      if (!res.ok || obj.ok === false) {
        const status = [401, 403].includes(res.status)
          ? 3
          : res.status === 404 && ["/capabilities", "/manifest", "/call"].includes(path)
            ? 4
            : 6;
        const retry = obj.error?.retryable ?? [408, 429, 502, 503, 504].includes(res.status);
        throw new Failure(
          status,
          identifier(obj.error?.code, status === 4 ? "unsupported_api" : "http_" + res.status),
          safe && retry === true,
        );
      }
      check(obj.ok === true && object(obj.data), 4, "unsupported_api");
      return sanitize(obj.data, this.token);
    } catch (e) {
      if (e instanceof Failure) throw e;
      throw new Failure(5, signal.aborted ? "timeout" : "connection_failed", safe);
    }
  }

  async capabilities() {
    const caps = await this.request("/capabilities");
    check(
      caps.version && Array.isArray(caps.commands) && Array.isArray(caps.scopes),
      4,
      "unsupported_api",
    );
    check(
      caps.scopes.every((s: string) => ["read", "content", "subscribe"].includes(s)),
      3,
      "restricted_token_required",
    );
    return caps;
  }

  async manifest(readOnly = false, requiredScope?: string) {
    const caps = await this.capabilities();
    check(!requiredScope || caps.scopes.includes(requiredScope), 3, "missing_scope");
    const data = await this.request("/manifest");
    check(data.protocol_version === 1 && Array.isArray(data.capabilities), 4, "unsupported_api");
    return (data.capabilities as Data[]).filter((c) => {
      if (!object(c)) return false;
      const scope = definitions.get(c.id)?.[0];
      return (
        scope &&
        c.scope === scope &&
        caps.scopes.includes(scope) &&
        (!readOnly || scope !== "subscribe") &&
        (c.risk === "read" || (!readOnly && scope === "subscribe" && c.risk === "write")) &&
        typeof c.description === "string" &&
        object(c.inputSchema) &&
        object(c.outputSchema)
      );
    });
  }

  async describe(id: string, readOnly = false) {
    const scope = definitions.get(id)?.[0];
    check(scope && !(readOnly && scope === "subscribe"), 4, "missing_capability");
    const item = (await this.manifest(readOnly, scope)).find((c) => c.id === id);
    check(item, 4, "missing_capability");
    return item;
  }

  async call(id: string, input: Data, readOnly = false) {
    validate(id, input);
    await this.describe(id, readOnly);
    return this.request("/call", { id, input });
  }

  async shortcut(id: string, input: Data) {
    if (id === "channels.list") return this.call(id, input);
    const scope = validate(id, input);
    const caps = await this.capabilities();
    check(caps.commands.includes(id.replace(".", " ")), 4, "missing_capability");
    check(caps.scopes.includes(scope), 3, "missing_scope");
    if (scope === "subscribe") return this.request("/" + id.replace(".", "/"), input);
    const { id: key, ...params } = input;
    if (id === "summaries.show") return this.request("/summaries/" + key);
    const path =
      id === "epg.search"
        ? "/epg/search"
        : id === "recordings.list"
          ? "/recordings"
          : "/recordings/" + key + "/transcript";
    return this.request(path + "?" + new URLSearchParams(params));
  }
}
