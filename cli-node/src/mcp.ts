import { createRequire } from "node:module";
import { createInterface } from "node:readline";
import { Client, Failure, object, type Data } from "./client.js";

export const { name, version } = createRequire(import.meta.url)("../package.json");
const versions = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"];

export async function serve(seconds: number) {
  const lines = createInterface({ input: process.stdin, crlfDelay: Infinity });
  for await (const line of lines) {
    let msg: Data;
    const send = (packet: Data) => console.log(JSON.stringify({ jsonrpc: "2.0", ...packet }));
    const error = (id: unknown, code: number, message: string) =>
      send({ id, error: { code, message } });
    try {
      msg = JSON.parse(line);
    } catch {
      error(null, -32700, "Parse error");
      continue;
    }
    if (
      !object(msg) ||
      msg.jsonrpc !== "2.0" ||
      typeof msg.method !== "string" ||
      ("id" in msg && typeof msg.id !== "string" && !Number.isSafeInteger(msg.id))
    ) {
      error(null, -32600, "Invalid request");
      continue;
    }
    const { id, method, params } = msg;
    if (id === undefined) continue;
    const result = (value: Data) => send({ id, result: value });
    try {
      if (method === "initialize") {
        result({
          protocolVersion: versions.includes(params?.protocolVersion)
            ? params.protocolVersion
            : versions[0],
          capabilities: { tools: {} },
          serverInfo: { name, version },
        });
      } else if (method === "ping") result({});
      else if (method === "tools/list") {
        const items = await new Client(seconds).manifest(true);
        result({
          tools: items.map(({ id, description, inputSchema, outputSchema }) => ({
            name: id,
            description,
            inputSchema,
            outputSchema,
            annotations: { readOnlyHint: true },
          })),
        });
      } else if (method === "tools/call") {
        if (typeof params?.name !== "string") {
          error(id, -32602, "Invalid params");
          continue;
        }
        const data = await new Client(seconds).call(
          params.name,
          params.arguments === undefined ? {} : params.arguments,
          true,
        );
        result({
          content: [{ type: "text", text: JSON.stringify(data) }],
          structuredContent: data,
        });
      } else error(id, -32601, "Method not found");
    } catch (e) {
      const message = e instanceof Failure ? e.code : "request_failed";
      if (method === "tools/call")
        result({ isError: true, content: [{ type: "text", text: message }] });
      else error(id, -32603, message);
    }
  }
}
