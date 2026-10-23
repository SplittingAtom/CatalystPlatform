import { describe, expect, it } from "vitest";
import { ITEM_KIND_META, MAX_LINK_NAME, MAX_LINK_URI, pickContent, pickLink, pickText, type PickTarget } from "../src/model";

const table: PickTarget = { kind: "table", catalog: "sales", namespace: "crm", name: "orders" };
const view: PickTarget = { kind: "view", catalog: "mlb", namespace: "lahman", name: "top_hitters" };
const ns: PickTarget = { kind: "namespace", catalog: "sales", namespace: "crm" };
const cat: PickTarget = { kind: "catalog", catalog: "sales" };

describe("pickLink", () => {
  it("describes a table exactly as Kobe expects", () => {
    expect(pickLink(table)).toEqual({
      type: "resource_link",
      uri: "catalyst://lakehouse/sales/crm/orders",
      name: "sales.crm.orders",
      title: "orders",
      _meta: { [ITEM_KIND_META]: "table" },
    });
    expect(ITEM_KIND_META).toBe("io.kobe/item-kind");
  });

  it("uses the object's own kind for a view and the row kind for catalog and namespace", () => {
    expect(pickLink(view)).toMatchObject({ uri: "catalyst://lakehouse/mlb/lahman/top_hitters", name: "mlb.lahman.top_hitters", title: "top_hitters", _meta: { "io.kobe/item-kind": "view" } });
    expect(pickLink(ns)).toEqual({ type: "resource_link", uri: "catalyst://lakehouse/sales/crm", name: "sales.crm", title: "crm", _meta: { "io.kobe/item-kind": "namespace" } });
    expect(pickLink(cat)).toEqual({ type: "resource_link", uri: "catalyst://lakehouse/sales", name: "sales", title: "sales", _meta: { "io.kobe/item-kind": "catalog" } });
  });

  it("percent-encodes each path segment", () => {
    const odd: PickTarget = { kind: "table", catalog: "a b", namespace: "x/y", name: "q?#" };
    expect(pickLink(odd)?.uri).toBe("catalyst://lakehouse/a%20b/x%2Fy/q%3F%23");
    expect(pickLink(odd)?.name).toBe("a b.x/y.q?#");
  });

  it("sends no link when the name or uri would exceed the caps", () => {
    const long = "x".repeat(255);
    expect(pickLink({ kind: "table", catalog: long, namespace: long, name: long })).toBeNull();
    expect(pickLink({ kind: "catalog", catalog: "y".repeat(MAX_LINK_NAME) })?.name.length).toBe(MAX_LINK_NAME);
    expect(pickLink({ kind: "catalog", catalog: "y".repeat(MAX_LINK_NAME + 1) })).toBeNull();
    // 300 chars of name, but each encodes to 9 bytes: the uri cap trips first.
    expect(pickLink({ kind: "catalog", catalog: "€".repeat(300) })).toBeNull();
    expect(MAX_LINK_NAME).toBeLessThan(512);
    expect(MAX_LINK_URI).toBeLessThan(2048);
  });
});

describe("pickContent", () => {
  it("keeps the text block first and exactly as before, then one link", () => {
    expect(pickContent(table)).toEqual([{ type: "text", text: pickText(table) }, pickLink(table)]);
    expect(pickContent(table)[0]).toEqual({ type: "text", text: "`sales.crm.orders`" });
  });

  it("falls back to the text block alone when no link fits", () => {
    const long = "x".repeat(255);
    const t: PickTarget = { kind: "table", catalog: long, namespace: long, name: long };
    expect(pickContent(t)).toEqual([{ type: "text", text: pickText(t) }]);
  });
});
