import { describe, it, expect } from "vitest";
import {
  CARDINALITY_MERMAID,
  CARDINALITY_LABELS,
  CARDINALITY_COLORS,
  CARDINALITY_CYCLE,
  ERD_DRAG_TYPES,
  ERD_CARD_WIDTH,
  ERD_CARD_HEADER_HEIGHT,
} from "../erd-types";
import type { Cardinality } from "../erd-types";

describe("ERD type constants", () => {
  it("CARDINALITY_MERMAID covers all cardinality types", () => {
    const allTypes: Cardinality[] = ["one-to-one", "one-to-many", "many-to-one", "many-to-many"];
    for (const type of allTypes) {
      expect(CARDINALITY_MERMAID[type]).toBeDefined();
      expect(typeof CARDINALITY_MERMAID[type]).toBe("string");
    }
  });

  it("CARDINALITY_MERMAID uses valid Mermaid notation", () => {
    expect(CARDINALITY_MERMAID["one-to-one"]).toBe("||--||");
    expect(CARDINALITY_MERMAID["one-to-many"]).toBe("||--o{");
    expect(CARDINALITY_MERMAID["many-to-one"]).toBe("}o--||");
    expect(CARDINALITY_MERMAID["many-to-many"]).toBe("}o--o{");
  });

  it("CARDINALITY_LABELS provides human-readable labels", () => {
    expect(CARDINALITY_LABELS["one-to-one"]).toBe("1:1");
    expect(CARDINALITY_LABELS["one-to-many"]).toBe("1:N");
    expect(CARDINALITY_LABELS["many-to-one"]).toBe("N:1");
    expect(CARDINALITY_LABELS["many-to-many"]).toBe("N:N");
  });

  it("CARDINALITY_COLORS has all required color properties", () => {
    const allTypes: Cardinality[] = ["one-to-one", "one-to-many", "many-to-one", "many-to-many"];
    for (const type of allTypes) {
      const colors = CARDINALITY_COLORS[type];
      expect(colors).toBeDefined();
      expect(colors.bg).toBeDefined();
      expect(colors.border).toBeDefined();
      expect(colors.text).toBeDefined();
      // Colors should be valid hex strings
      expect(colors.bg).toMatch(/^#[0-9a-fA-F]{6}$/);
      expect(colors.border).toMatch(/^#[0-9a-fA-F]{6}$/);
      expect(colors.text).toMatch(/^#[0-9a-fA-F]{6}$/);
    }
  });

  it("CARDINALITY_CYCLE contains all four types exactly once", () => {
    expect(CARDINALITY_CYCLE).toHaveLength(4);
    expect(new Set(CARDINALITY_CYCLE).size).toBe(4);
    expect(CARDINALITY_CYCLE).toContain("one-to-one");
    expect(CARDINALITY_CYCLE).toContain("one-to-many");
    expect(CARDINALITY_CYCLE).toContain("many-to-one");
    expect(CARDINALITY_CYCLE).toContain("many-to-many");
  });

  it("ERD_DRAG_TYPES has unique values", () => {
    const values = Object.values(ERD_DRAG_TYPES);
    expect(new Set(values).size).toBe(values.length);
  });

  it("ERD card dimensions are positive numbers", () => {
    expect(ERD_CARD_WIDTH).toBeGreaterThan(0);
    expect(ERD_CARD_HEADER_HEIGHT).toBeGreaterThan(0);
  });

  it("all CARDINALITY maps have the same keys", () => {
    const mermaidKeys = Object.keys(CARDINALITY_MERMAID).sort();
    const labelKeys = Object.keys(CARDINALITY_LABELS).sort();
    const colorKeys = Object.keys(CARDINALITY_COLORS).sort();
    expect(mermaidKeys).toEqual(labelKeys);
    expect(mermaidKeys).toEqual(colorKeys);
  });
});
