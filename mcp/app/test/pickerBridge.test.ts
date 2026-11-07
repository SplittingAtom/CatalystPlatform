import { App } from "@modelcontextprotocol/ext-apps";
import { describe, expect, it } from "vitest";
import { DRAG_METHODS, pickerBridge } from "../src/picker/pickerBridge";

function fakeApp(over: Partial<Record<string, unknown>>) {
  const sent: unknown[] = [];
  const app = {
    callServerTool: async () => ({ structuredContent: { x: 1 }, content: [] }),
    sendMessage: async (p: unknown) => void sent.push(["msg", p]),
    getHostContext: () => ({ availableDisplayModes: ["inline"] }),
    notification: async (n: unknown) => void sent.push(["note", n]),
    ...over,
  };
  return { app: app as unknown as App, sent };
}

describe("pickerBridge", () => {
  it("keeps the shared bridge's calls", async () => {
    const { app, sent } = fakeApp({});
    const b = pickerBridge(app);
    expect(await b.callTool("t", {})).toEqual({ ok: true, value: { x: 1 } });
    await b.sendMessage("`a`");
    expect(sent).toEqual([["msg", { role: "user", content: [{ type: "text", text: "`a`" }] }]]);
    expect(b.canFullscreen()).toBe(false);
  });

  it("sends the four drag notifications fire-and-forget with the contract's methods and params", () => {
    const { app, sent } = fakeApp({});
    const b = pickerBridge(app);
    const item = { kind: "table" as const, catalog: "a", namespace: "b", name: "c", identifier: "a.b.c", uri: "catalyst://lakehouse/a/b/c" };
    expect(b.dragStart(item, 12, -3)).toBeUndefined();
    b.dragMove(400.5, 20);
    b.dragEnd(-10, 999);
    b.dragCancel();
    expect(sent).toEqual([
      ["note", { method: "kobe/notifications/drag-start", params: { item, x: 12, y: -3 } }],
      ["note", { method: "kobe/notifications/drag-move", params: { x: 400.5, y: 20 } }],
      ["note", { method: "kobe/notifications/drag-end", params: { x: -10, y: 999 } }],
      ["note", { method: "kobe/notifications/drag-cancel", params: {} }],
    ]);
  });

  it("drops a drag notification the App refuses or throws on, without an unhandled rejection", async () => {
    const rejecting = fakeApp({ notification: async () => { throw new Error("Not connected"); } });
    expect(() => pickerBridge(rejecting.app).dragCancel()).not.toThrow();
    const throwing = fakeApp({ notification: () => { throw new Error("sync"); } });
    expect(() => pickerBridge(throwing.app).dragMove(1, 2)).not.toThrow();
    await Promise.resolve();
  });
});

describe("pickerBridge drag notifications through the real ext-apps App", () => {
  it("reach the transport as plain JSON-RPC notifications, unvalidated and unwrapped", async () => {
    const out: Record<string, unknown>[] = [];
    const transport = {
      onmessage: undefined as ((m: unknown) => void) | undefined,
      async start() {},
      async close() {},
      async send(m: Record<string, unknown> & { id?: number; params?: { protocolVersion?: string } }) {
        out.push(m);
        if (m.method === "ui/initialize") {
          const result = { protocolVersion: m.params?.protocolVersion, hostInfo: { name: "host", version: "1" }, hostCapabilities: {}, hostContext: {} };
          queueMicrotask(() => transport.onmessage?.({ jsonrpc: "2.0", id: m.id, result }));
        }
      },
    };
    const app = new App({ name: "lakehouse-picker", version: "1.0.0" }, {});
    await app.connect(transport as unknown as Parameters<App["connect"]>[0]);
    const b = pickerBridge(app);
    const item = { kind: "catalog" as const, catalog: "mlb", identifier: "mlb", uri: "catalyst://lakehouse/mlb" };
    b.dragStart(item, 5, 6);
    b.dragMove(7, 8);
    b.dragEnd(9, 10);
    b.dragCancel();
    await new Promise((r) => setTimeout(r, 0));
    expect(out.filter((m) => String(m.method).startsWith("kobe/"))).toEqual([
      { jsonrpc: "2.0", method: DRAG_METHODS.start, params: { item, x: 5, y: 6 } },
      { jsonrpc: "2.0", method: DRAG_METHODS.move, params: { x: 7, y: 8 } },
      { jsonrpc: "2.0", method: DRAG_METHODS.end, params: { x: 9, y: 10 } },
      { jsonrpc: "2.0", method: DRAG_METHODS.cancel, params: {} },
    ]);
  });
});
