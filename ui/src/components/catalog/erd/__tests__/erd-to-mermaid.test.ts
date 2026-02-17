import { describe, it, expect } from "vitest";
import { erdToMermaid } from "../erd-to-mermaid";
import type { ErdCanvasState } from "../erd-types";

// Realistic baseball.mlb schemas from actual Iceberg catalog
const BATTING_SCHEMA = [
  { field_id: 1, name: "player_id", type: "string", nullable: true },
  { field_id: 2, name: "year_id", type: "long", nullable: true },
  { field_id: 3, name: "stint", type: "long", nullable: true },
  { field_id: 4, name: "team_id", type: "string", nullable: true },
  { field_id: 5, name: "lg_id", type: "string", nullable: true },
  { field_id: 6, name: "g", type: "long", nullable: true },
  { field_id: 7, name: "ab", type: "long", nullable: true },
  { field_id: 8, name: "r", type: "long", nullable: true },
  { field_id: 9, name: "h", type: "long", nullable: true },
];

const PEOPLE_SCHEMA = [
  { field_id: 1, name: "id", type: "long", nullable: true },
  { field_id: 2, name: "player_id", type: "string", nullable: true },
  { field_id: 3, name: "birth_year", type: "long", nullable: true },
  { field_id: 4, name: "name_first", type: "string", nullable: true },
  { field_id: 5, name: "name_last", type: "string", nullable: true },
  { field_id: 6, name: "debut", type: "date", nullable: true },
];

const TEAMS_SCHEMA = [
  { field_id: 1, name: "year_id", type: "long", nullable: true },
  { field_id: 2, name: "lg_id", type: "string", nullable: true },
  { field_id: 3, name: "team_id", type: "string", nullable: true },
  { field_id: 4, name: "franch_id", type: "string", nullable: true },
  { field_id: 5, name: "name", type: "string", nullable: true },
];

const PITCHING_SCHEMA = [
  { field_id: 1, name: "player_id", type: "string", nullable: true },
  { field_id: 2, name: "year_id", type: "long", nullable: true },
  { field_id: 3, name: "team_id", type: "string", nullable: true },
  { field_id: 4, name: "w", type: "long", nullable: true },
  { field_id: 5, name: "era", type: "double", nullable: true },
];

describe("erdToMermaid", () => {
  it("generates empty erDiagram for empty state", () => {
    const state: ErdCanvasState = {
      version: 1,
      nodes: [],
      relationships: [],
      zoom: 100,
      pan: { x: 0, y: 0 },
    };

    const result = erdToMermaid(state);
    expect(result).toBe("erDiagram");
  });

  it("generates entity block for a single table", () => {
    const state: ErdCanvasState = {
      version: 1,
      nodes: [
        {
          id: "batting",
          type: "table",
          position: { x: 50, y: 50 },
          collapsed: false,
          schema: BATTING_SCHEMA,
        },
      ],
      relationships: [],
      zoom: 100,
      pan: { x: 0, y: 0 },
    };

    const result = erdToMermaid(state);
    expect(result).toContain("erDiagram");
    expect(result).toContain("batting {");
    expect(result).toContain("string player_id");
    expect(result).toContain("long year_id");
    expect(result).toContain("string team_id");
    expect(result).toContain("long ab");
  });

  it("generates correct PK/FK annotations for batting-people relationship", () => {
    const state: ErdCanvasState = {
      version: 1,
      nodes: [
        {
          id: "batting",
          type: "table",
          position: { x: 50, y: 50 },
          collapsed: false,
          schema: BATTING_SCHEMA,
        },
        {
          id: "people",
          type: "table",
          position: { x: 450, y: 50 },
          collapsed: false,
          schema: PEOPLE_SCHEMA,
        },
      ],
      relationships: [
        {
          id: "rel-1",
          source: "batting",
          sourceField: "player_id",
          target: "people",
          targetField: "player_id",
          cardinality: "many-to-one",
        },
      ],
      zoom: 100,
      pan: { x: 0, y: 0 },
    };

    const result = erdToMermaid(state);

    // batting.player_id should have FK annotation (it's the source)
    expect(result).toMatch(/string player_id FK/);

    // people.player_id should have PK annotation (it's the target)
    expect(result).toMatch(/string player_id PK/);

    // Relationship line with many-to-one notation
    expect(result).toContain('}o--||');
    expect(result).toContain('"player_id -> player_id"');
  });

  it("generates multi-table baseball ERD with batting, people, and teams", () => {
    const state: ErdCanvasState = {
      version: 1,
      nodes: [
        {
          id: "batting",
          type: "table",
          position: { x: 50, y: 50 },
          collapsed: false,
          schema: BATTING_SCHEMA,
        },
        {
          id: "people",
          type: "table",
          position: { x: 450, y: 50 },
          collapsed: false,
          schema: PEOPLE_SCHEMA,
        },
        {
          id: "teams",
          type: "table",
          position: { x: 450, y: 350 },
          collapsed: false,
          schema: TEAMS_SCHEMA,
        },
      ],
      relationships: [
        {
          id: "rel-1",
          source: "batting",
          sourceField: "player_id",
          target: "people",
          targetField: "player_id",
          cardinality: "many-to-one",
        },
        {
          id: "rel-2",
          source: "batting",
          sourceField: "team_id",
          target: "teams",
          targetField: "team_id",
          cardinality: "many-to-one",
        },
      ],
      zoom: 100,
      pan: { x: 0, y: 0 },
    };

    const result = erdToMermaid(state);

    // All three tables present
    expect(result).toContain("batting {");
    expect(result).toContain("people {");
    expect(result).toContain("teams {");

    // Two relationship lines
    const relLines = result.split("\n").filter((l) => l.includes("}o--||"));
    expect(relLines).toHaveLength(2);

    // batting should have both FK annotations
    const battingBlock = extractEntityBlock(result, "batting");
    expect(battingBlock).toContain("player_id FK");
    expect(battingBlock).toContain("team_id FK");
  });

  it("handles all cardinality types", () => {
    const baseState: ErdCanvasState = {
      version: 1,
      nodes: [
        {
          id: "batting",
          type: "table",
          position: { x: 0, y: 0 },
          collapsed: false,
          schema: [{ field_id: 1, name: "player_id", type: "string", nullable: true }],
        },
        {
          id: "people",
          type: "table",
          position: { x: 400, y: 0 },
          collapsed: false,
          schema: [{ field_id: 1, name: "player_id", type: "string", nullable: true }],
        },
      ],
      relationships: [],
      zoom: 100,
      pan: { x: 0, y: 0 },
    };

    const cases: Array<{ cardinality: "one-to-one" | "one-to-many" | "many-to-one" | "many-to-many"; notation: string }> = [
      { cardinality: "one-to-one", notation: "||--||" },
      { cardinality: "one-to-many", notation: "||--o{" },
      { cardinality: "many-to-one", notation: "}o--||" },
      { cardinality: "many-to-many", notation: "}o--o{" },
    ];

    for (const { cardinality, notation } of cases) {
      const state = {
        ...baseState,
        relationships: [
          {
            id: "rel-1",
            source: "batting",
            sourceField: "player_id",
            target: "people",
            targetField: "player_id",
            cardinality,
          },
        ],
      };

      const result = erdToMermaid(state);
      expect(result).toContain(notation);
    }
  });

  it("maps Iceberg types correctly", () => {
    const state: ErdCanvasState = {
      version: 1,
      nodes: [
        {
          id: "mixed",
          type: "table",
          position: { x: 0, y: 0 },
          collapsed: false,
          schema: [
            { field_id: 1, name: "name", type: "string", nullable: true },
            { field_id: 2, name: "count", type: "long", nullable: true },
            { field_id: 3, name: "avg", type: "double", nullable: true },
            { field_id: 4, name: "active", type: "boolean", nullable: true },
            { field_id: 5, name: "debut", type: "date", nullable: true },
            { field_id: 6, name: "created", type: "timestamptz", nullable: true },
          ],
        },
      ],
      relationships: [],
      zoom: 100,
      pan: { x: 0, y: 0 },
    };

    const result = erdToMermaid(state);
    expect(result).toContain("string name");
    expect(result).toContain("long count");
    expect(result).toContain("double avg");
    expect(result).toContain("boolean active");
    expect(result).toContain("date debut");
    expect(result).toContain("timestamp created");
  });

  it("handles PK+FK dual annotation on shared columns", () => {
    // batting.player_id is both FK (source) to people, and PK (target) from pitching
    const state: ErdCanvasState = {
      version: 1,
      nodes: [
        {
          id: "batting",
          type: "table",
          position: { x: 0, y: 0 },
          collapsed: false,
          schema: [{ field_id: 1, name: "player_id", type: "string", nullable: true }],
        },
        {
          id: "people",
          type: "table",
          position: { x: 400, y: 0 },
          collapsed: false,
          schema: [{ field_id: 1, name: "player_id", type: "string", nullable: true }],
        },
        {
          id: "pitching",
          type: "table",
          position: { x: 0, y: 300 },
          collapsed: false,
          schema: [{ field_id: 1, name: "player_id", type: "string", nullable: true }],
        },
      ],
      relationships: [
        {
          id: "rel-1",
          source: "batting",
          sourceField: "player_id",
          target: "people",
          targetField: "player_id",
          cardinality: "many-to-one",
        },
        {
          id: "rel-2",
          source: "pitching",
          sourceField: "player_id",
          target: "batting",
          targetField: "player_id",
          cardinality: "many-to-one",
        },
      ],
      zoom: 100,
      pan: { x: 0, y: 0 },
    };

    const result = erdToMermaid(state);
    const battingBlock = extractEntityBlock(result, "batting");
    // Should have both PK and FK
    expect(battingBlock).toContain("PK,FK");
  });

  it("sanitizes special characters in names", () => {
    const state: ErdCanvasState = {
      version: 1,
      nodes: [
        {
          id: "my-table",
          type: "table",
          position: { x: 0, y: 0 },
          collapsed: false,
          schema: [
            { field_id: 1, name: "field.name", type: "string", nullable: true },
          ],
        },
      ],
      relationships: [],
      zoom: 100,
      pan: { x: 0, y: 0 },
    };

    const result = erdToMermaid(state);
    // Hyphens and dots should be replaced with underscores
    expect(result).toContain("my_table {");
    expect(result).toContain("field_name");
    expect(result).not.toContain("my-table");
    expect(result).not.toContain("field.name");
  });
});

// Helper to extract entity block content from Mermaid output
function extractEntityBlock(mermaid: string, entityName: string): string {
  const lines = mermaid.split("\n");
  const startIdx = lines.findIndex((l) => l.trim().startsWith(`${entityName} {`));
  if (startIdx === -1) return "";
  const endIdx = lines.findIndex((l, i) => i > startIdx && l.trim() === "}");
  return lines.slice(startIdx, endIdx + 1).join("\n");
}
