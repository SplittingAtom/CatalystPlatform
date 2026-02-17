import { describe, it, expect } from "vitest";
import { autoLayoutNodes, nextNodePosition } from "../erd-layout";
import type { ErdNode } from "../erd-types";

function makeNode(id: string, x = 0, y = 0): ErdNode {
  return {
    id,
    type: "table",
    position: { x, y },
    collapsed: false,
    schema: [],
  };
}

describe("autoLayoutNodes", () => {
  it("returns empty array for no nodes", () => {
    expect(autoLayoutNodes([])).toEqual([]);
  });

  it("places single node at start position", () => {
    const nodes = [makeNode("batting")];
    const result = autoLayoutNodes(nodes);
    expect(result[0].position).toEqual({ x: 50, y: 50 });
  });

  it("arranges baseball tables in 3-column grid", () => {
    const nodes = [
      makeNode("batting"),
      makeNode("pitching"),
      makeNode("fielding"),
      makeNode("people"),
      makeNode("teams"),
      makeNode("salaries"),
    ];

    const result = autoLayoutNodes(nodes);

    // Row 1: 3 tables
    expect(result[0].position).toEqual({ x: 50, y: 50 });   // batting
    expect(result[1].position).toEqual({ x: 450, y: 50 });  // pitching
    expect(result[2].position).toEqual({ x: 850, y: 50 });  // fielding

    // Row 2: 3 tables
    expect(result[3].position).toEqual({ x: 50, y: 350 });  // people
    expect(result[4].position).toEqual({ x: 450, y: 350 }); // teams
    expect(result[5].position).toEqual({ x: 850, y: 350 }); // salaries
  });

  it("does not mutate original nodes", () => {
    const nodes = [makeNode("batting", 999, 999)];
    const result = autoLayoutNodes(nodes);

    expect(result[0].position).toEqual({ x: 50, y: 50 });
    expect(nodes[0].position).toEqual({ x: 999, y: 999 });
    expect(result[0]).not.toBe(nodes[0]);
  });

  it("preserves non-position properties", () => {
    const node: ErdNode = {
      id: "batting",
      type: "table",
      position: { x: 0, y: 0 },
      collapsed: true,
      schema: [
        { field_id: 1, name: "player_id", type: "string", nullable: true },
      ],
      warning: "stale",
    };

    const result = autoLayoutNodes([node]);
    expect(result[0].id).toBe("batting");
    expect(result[0].type).toBe("table");
    expect(result[0].collapsed).toBe(true);
    expect(result[0].schema).toHaveLength(1);
    expect(result[0].warning).toBe("stale");
  });
});

describe("nextNodePosition", () => {
  it("returns start position for empty canvas", () => {
    expect(nextNodePosition([])).toEqual({ x: 50, y: 50 });
  });

  it("returns second column position for one existing node", () => {
    expect(nextNodePosition([makeNode("batting")])).toEqual({ x: 450, y: 50 });
  });

  it("wraps to second row after 3 nodes", () => {
    const nodes = [makeNode("a"), makeNode("b"), makeNode("c")];
    expect(nextNodePosition(nodes)).toEqual({ x: 50, y: 350 });
  });

  it("handles large namespace (27 tables like baseball.mlb)", () => {
    const nodes = Array.from({ length: 27 }, (_, i) => makeNode(`table${i}`));
    const next = nextNodePosition(nodes);
    // 27 = 9 rows * 3 columns, so next is row 10 col 1
    expect(next).toEqual({ x: 50, y: 50 + 9 * 300 });
  });
});
