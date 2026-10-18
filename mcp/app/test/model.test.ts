import { describe, expect, it } from "vitest";
import { catalogsOf, cellText, errorText, identifier, matches, modelContextFor, useInChatText, type Selection } from "../src/model";

const sel: Selection = { catalog: "baseball", namespace: "mlb", name: "batting", kind: "table" };

describe("model", () => {
  it("builds the identifier and the exact Use-in-chat text", () => {
    expect(identifier(sel)).toBe("baseball.mlb.batting");
    expect(useInChatText(sel)).toBe("Use table `baseball.mlb.batting`");
  });

  it("builds the model context without column docs", () => {
    const ctx = modelContextFor(sel, [{ name: "id", type: "string", nullable: false, doc: "secret-ish doc" }]);
    expect(ctx.structuredContent).toEqual({
      catalog: "baseball",
      namespace: "mlb",
      name: "batting",
      kind: "table",
      identifier: "baseball.mlb.batting",
      columns: [{ name: "id", type: "string", nullable: false }],
    });
    expect(ctx.text).toContain("baseball.mlb.batting");
  });

  it("matches case-insensitively and treats blank as match-all", () => {
    expect(matches("Batting", "bat")).toBe(true);
    expect(matches("pitching", "bat")).toBe(false);
    expect(matches("anything", "  ")).toBe(true);
  });

  it("renders cells", () => {
    expect(cellText(null)).toBe("∅");
    expect(cellText(undefined)).toBe("∅");
    expect(cellText(3)).toBe("3");
    expect(cellText({ a: 1 })).toBe('{"a":1}');
  });

  it("extracts error detail from the Python-shaped JSON", () => {
    expect(errorText('{"status_code":404,"detail":"Table not found"}')).toBe("Table not found (HTTP 404)");
    expect(errorText('{"detail":{"msg":"x"}}')).toBe('{"msg":"x"}');
    expect(errorText("plain")).toBe("plain");
    expect(errorText(undefined)).toBe("The request failed.");
  });

  it("accepts only well-shaped catalogs from untrusted results", () => {
    expect(catalogsOf(null)).toEqual([]);
    expect(catalogsOf({ catalogs: "x" })).toEqual([]);
    expect(catalogsOf({ catalogs: [{ name: "a", namespace_count: 2 }, { name: 1 }, null] })).toEqual([{ name: "a", namespace_count: 2 }]);
  });
});
