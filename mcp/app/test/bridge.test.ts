import type { App } from "@modelcontextprotocol/ext-apps";
import { describe, expect, it } from "vitest";
import { appBridge } from "../src/bridge";

function fakeApp(over: Partial<Record<string, unknown>>) {
  const sent: unknown[] = [];
  const app = {
    callServerTool: async () => ({ structuredContent: { x: 1 }, content: [] }),
    updateModelContext: async (p: unknown) => void sent.push(["ctx", p]),
    sendMessage: async (p: unknown) => void sent.push(["msg", p]),
    getHostContext: () => ({ availableDisplayModes: ["inline"] }),
    requestDisplayMode: async ({ mode }: { mode: string }) => ({ mode }),
    ...over,
  };
  return { app: app as unknown as App, sent };
}

describe("appBridge", () => {
  it("returns structuredContent on success", async () => {
    const { app } = fakeApp({});
    expect(await appBridge(app).callTool("t", {})).toEqual({ ok: true, value: { x: 1 } });
  });

  it("turns isError results and thrown errors into failures", async () => {
    const err = fakeApp({ callServerTool: async () => ({ isError: true, content: [{ type: "text", text: '{"status_code":403,"detail":"Forbidden"}' }] }) });
    expect(await appBridge(err.app).callTool("t", {})).toEqual({ ok: false, error: "Forbidden (HTTP 403)" });
    const thrown = fakeApp({ callServerTool: async () => { throw new Error("-32013 too many"); } });
    expect(await appBridge(thrown.app).callTool("t", {})).toEqual({ ok: false, error: "-32013 too many" });
  });

  it("sends the message as role user text and the context with structured + text", async () => {
    const { app, sent } = fakeApp({});
    const b = appBridge(app);
    await b.sendMessage("Use table `a.b.c`");
    await b.updateModelContext({ structuredContent: { catalog: "a", namespace: "b", name: "c", kind: "table", identifier: "a.b.c", columns: [] }, text: "t" });
    expect(sent[0]).toEqual(["msg", { role: "user", content: [{ type: "text", text: "Use table `a.b.c`" }] }]);
    expect(sent[1]).toEqual(["ctx", { structuredContent: expect.objectContaining({ identifier: "a.b.c" }), content: [{ type: "text", text: "t" }] }]);
  });

  it("sends a content array through untouched", async () => {
    const { app, sent } = fakeApp({});
    const content = [
      { type: "text" as const, text: "`a.b.c`" },
      { type: "resource_link" as const, uri: "catalyst://lakehouse/a/b/c", name: "a.b.c", title: "c", _meta: { "io.kobe/item-kind": "table" } },
    ];
    await appBridge(app).sendMessage(content);
    expect(sent[0]).toEqual(["msg", { role: "user", content }]);
  });

  it("reports full screen only when the host lists it", () => {
    expect(appBridge(fakeApp({}).app).canFullscreen()).toBe(false);
    expect(appBridge(fakeApp({ getHostContext: () => ({ availableDisplayModes: ["inline", "fullscreen"] }) }).app).canFullscreen()).toBe(true);
    expect(appBridge(fakeApp({ getHostContext: () => undefined }).app).canFullscreen()).toBe(false);
  });
});
