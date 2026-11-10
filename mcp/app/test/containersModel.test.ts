import { describe, expect, it } from "vitest";
import { containerContext, containersOf, countText, filterContainers, statusClass, useInChatText } from "../src/foundry/containers/model";

const ID = "3f2b1c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";
const ID2 = "4f2b1c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";

const good = {
  id: ID, slug: "jupyterlab", name: "JupyterLab", description: "Notebooks", status: "ready", app_port: 8888,
  supported_types: ["development", "agent"], supports_pause: true,
};

describe("containersOf", () => {
  it("keeps a valid listing", () => {
    expect(containersOf({ workspace_ref: "acme", containers: [good], count: 1, truncated: true })).toEqual({
      workspaceRef: "acme",
      truncated: true,
      containers: [{ id: ID, slug: "jupyterlab", name: "JupyterLab", description: "Notebooks", status: "ready", appPort: 8888, supportedTypes: ["development", "agent"], supportsPause: true }],
    });
  });
  it("drops rows with a bad id or name and survives junk", () => {
    const v = { containers: [
      { ...good, id: ID.toUpperCase() }, { ...good, id: "nope" }, { ...good, id: 5 },
      { ...good, name: "" }, { ...good, name: "n".repeat(201) }, { ...good, name: 7 },
      null, 3, "x", [good], { ...good, id: ID2 },
    ] };
    expect(containersOf(v).containers.map((c) => c.id)).toEqual([ID2]);
    for (const junk of [null, undefined, 3, "x", [], { containers: "x" }, { containers: null }]) {
      expect(containersOf(junk)).toEqual({ workspaceRef: "", containers: [], truncated: false });
    }
  });
  it("drops invalid optional fields but keeps the row", () => {
    const [c] = containersOf({ workspace_ref: "Bad Ref", truncated: "yes", containers: [{
      id: ID, name: "x", slug: "-bad", description: "d".repeat(1001), status: "Ready!", app_port: 70000,
      supported_types: ["model", "evil", 3, "model", "application"], supports_pause: "yes",
    }] }).containers;
    expect(c).toEqual({ id: ID, name: "x", supportedTypes: ["application", "model"] });
    expect(containersOf({ workspace_ref: "Bad Ref" }).workspaceRef).toBe("");
    for (const app_port of [0, 1.5, "80", -1]) expect(containersOf({ containers: [{ id: ID, name: "x", app_port }] }).containers[0]?.appPort).toBeUndefined();
  });
});

describe("filterContainers", () => {
  const list = containersOf({ containers: [good, { id: ID2, name: "Marimo AI", slug: "marimo-ai", supported_types: ["application"], description: "Reactive notebooks" }] }).containers;
  it("matches name, slug, description and type case-insensitively", () => {
    expect(filterContainers(list, "  ").length).toBe(2);
    expect(filterContainers(list, "MARIMO").map((c) => c.slug)).toEqual(["marimo-ai"]);
    expect(filterContainers(list, "jupyterlab").map((c) => c.slug)).toEqual(["jupyterlab"]);
    expect(filterContainers(list, "reactive").map((c) => c.slug)).toEqual(["marimo-ai"]);
    expect(filterContainers(list, "agent").map((c) => c.slug)).toEqual(["jupyterlab"]);
    expect(filterContainers(list, "notebooks").length).toBe(2);
    expect(filterContainers(list, "zzz")).toEqual([]);
  });
});

describe("messages", () => {
  const [c] = containersOf({ containers: [good] }).containers;
  it("builds the chat text and the context", () => {
    if (!c) throw new Error("no container");
    expect(useInChatText(c)).toBe(`Use Container \`jupyterlab\` (id \`${ID}\`)`);
    expect(useInChatText({ id: ID, name: "a`b", supportedTypes: [] })).toBe(`Use Container \`a'b\` (id \`${ID}\`)`);
    const ctx = containerContext(c);
    expect(ctx.text).toBe(`Selected Container JupyterLab (jupyterlab, id ${ID}): status ready, types development, agent, port 8888.`);
    expect(ctx.structuredContent.container).toEqual({ id: ID, slug: "jupyterlab", name: "JupyterLab", description: "Notebooks", status: "ready", app_port: 8888, supported_types: ["development", "agent"], supports_pause: true });
    expect(containerContext({ id: ID, name: "bare", supportedTypes: [] }).text).toBe(`Selected Container bare (id ${ID}): status unknown, types none.`);
  });
  it("counts and classes", () => {
    expect(countText(containersOf({ containers: [good, { id: ID2, name: "b", status: "building" }], truncated: true }))).toBe("2 containers, 1 ready (list truncated)");
    expect(countText(containersOf({ containers: [good] }))).toBe("1 container, 1 ready");
    expect([statusClass("ready"), statusClass("building"), statusClass("failed"), statusClass("stopped"), statusClass(undefined)])
      .toEqual(["status-ready", "status-building", "status-failed", "status-other", "status-other"]);
  });
});

describe("containersOf text guards (review follow-up)", () => {
  it("strips control characters from names and descriptions and drops names that are then empty", async () => {
    const { containersOf } = await import("../src/foundry/containers/model");
    const id = "3f2b1c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";
    const out = containersOf({ containers: [{ id, name: "Jupyter\u0007Lab\n", description: "Note\u0000books" }, { id, name: "\u0001\u0002" }] });
    expect(out.containers).toEqual([{ id, name: "JupyterLab", description: "Notebooks", supportedTypes: [] }]);
  });
});
