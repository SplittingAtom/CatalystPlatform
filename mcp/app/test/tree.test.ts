import { describe, expect, it } from "vitest";
import { catalogNodes, updateCatalog, updateNamespace } from "../src/tree";

describe("tree", () => {
  const base = catalogNodes([{ name: "a", namespace_count: 1 }, { name: "b", namespace_count: 0 }]);

  it("starts idle and closed", () => {
    expect(base.every((n) => !n.open && n.namespaces.state === "idle")).toBe(true);
  });

  it("updates immutably", () => {
    const next = updateCatalog(base, "a", (c) => ({ ...c, open: true }));
    expect(next).not.toBe(base);
    expect(base[0]?.open).toBe(false);
    expect(next[0]?.open).toBe(true);
    expect(next[1]).toBe(base[1]);
  });

  it("ignores namespace updates until namespaces are loaded", () => {
    expect(updateNamespace(base, "a", "x", (n) => ({ ...n, open: true }))[0]).toEqual(base[0]);
    const loaded = updateCatalog(base, "a", (c) => ({ ...c, namespaces: { state: "ready", items: [{ ns: { name: "x" }, open: false, objects: { state: "idle" } }] } }));
    const opened = updateNamespace(loaded, "a", "x", (n) => ({ ...n, open: true }));
    const ns = opened[0]?.namespaces;
    expect(ns?.state === "ready" && ns.items[0]?.open).toBe(true);
  });
});
