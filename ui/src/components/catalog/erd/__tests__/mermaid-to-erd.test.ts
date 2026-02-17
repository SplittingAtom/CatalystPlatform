import { describe, it, expect } from "vitest";
import { mermaidToErd } from "../mermaid-to-erd";

describe("mermaidToErd", () => {
  it("parses empty erDiagram", () => {
    const result = mermaidToErd("erDiagram");
    expect(result.nodes).toEqual([]);
    expect(result.relationships).toEqual([]);
  });

  it("parses a single baseball entity", () => {
    const mermaid = `erDiagram
    batting {
        string player_id FK
        long year_id
        string team_id FK
        long ab
        long h
    }`;

    const result = mermaidToErd(mermaid);
    expect(result.nodes).toHaveLength(1);
    expect(result.nodes![0].id).toBe("batting");
    expect(result.nodes![0].type).toBe("table");
    expect(result.nodes![0].collapsed).toBe(false);
  });

  it("parses multi-table baseball ERD with relationships", () => {
    const mermaid = `erDiagram
    batting {
        string player_id FK
        long year_id
        string team_id FK
    }
    people {
        string player_id PK
        string name_first
        string name_last
    }
    teams {
        string team_id PK
        string name
    }

    batting }o--|| people : "player_id -> player_id"
    batting }o--|| teams : "team_id -> team_id"`;

    const result = mermaidToErd(mermaid);

    // Nodes
    expect(result.nodes).toHaveLength(3);
    const nodeNames = result.nodes!.map((n) => n.id).sort();
    expect(nodeNames).toEqual(["batting", "people", "teams"]);

    // Relationships
    expect(result.relationships).toHaveLength(2);

    const playerRel = result.relationships!.find(
      (r) => r.source === "batting" && r.target === "people"
    );
    expect(playerRel).toBeDefined();
    expect(playerRel!.sourceField).toBe("player_id");
    expect(playerRel!.targetField).toBe("player_id");
    expect(playerRel!.cardinality).toBe("many-to-one");

    const teamRel = result.relationships!.find(
      (r) => r.source === "batting" && r.target === "teams"
    );
    expect(teamRel).toBeDefined();
    expect(teamRel!.sourceField).toBe("team_id");
    expect(teamRel!.targetField).toBe("team_id");
    expect(teamRel!.cardinality).toBe("many-to-one");
  });

  it("parses all cardinality notations", () => {
    const cases = [
      { notation: "||--||", expected: "one-to-one" },
      { notation: "||--o{", expected: "one-to-many" },
      { notation: "}o--||", expected: "many-to-one" },
      { notation: "}o--o{", expected: "many-to-many" },
    ] as const;

    for (const { notation, expected } of cases) {
      const mermaid = `erDiagram
    batting {
        string player_id
    }
    people {
        string player_id
    }

    batting ${notation} people : "player_id -> player_id"`;

      const result = mermaidToErd(mermaid);
      expect(result.relationships![0].cardinality).toBe(expected);
    }
  });

  it("assigns grid positions to nodes", () => {
    const mermaid = `erDiagram
    batting {
        string player_id
    }
    pitching {
        string player_id
    }
    fielding {
        string player_id
    }
    teams {
        string team_id
    }`;

    const result = mermaidToErd(mermaid);
    expect(result.nodes).toHaveLength(4);

    // First row: 3 columns
    expect(result.nodes![0].position).toEqual({ x: 50, y: 50 });
    expect(result.nodes![1].position).toEqual({ x: 450, y: 50 });
    expect(result.nodes![2].position).toEqual({ x: 850, y: 50 });
    // Second row
    expect(result.nodes![3].position).toEqual({ x: 50, y: 350 });
  });

  it("discovers entities from relationship lines even without blocks", () => {
    const mermaid = `erDiagram
    batting }o--|| people : "player_id -> player_id"`;

    const result = mermaidToErd(mermaid);
    const nodeNames = result.nodes!.map((n) => n.id).sort();
    expect(nodeNames).toEqual(["batting", "people"]);
    expect(result.relationships).toHaveLength(1);
  });

  it("roundtrips through erdToMermaid and back", async () => {
    // This tests that a Mermaid string produced by erdToMermaid can be re-imported
    const { erdToMermaid } = await import("../erd-to-mermaid");

    const originalState = {
      version: 1,
      nodes: [
        {
          id: "batting",
          type: "table" as const,
          position: { x: 50, y: 50 },
          collapsed: false,
          schema: [
            { field_id: 1, name: "player_id", type: "string", nullable: true },
            { field_id: 2, name: "team_id", type: "string", nullable: true },
          ],
        },
        {
          id: "people",
          type: "table" as const,
          position: { x: 450, y: 50 },
          collapsed: false,
          schema: [
            { field_id: 1, name: "player_id", type: "string", nullable: true },
          ],
        },
      ],
      relationships: [
        {
          id: "rel-1",
          source: "batting",
          sourceField: "player_id",
          target: "people",
          targetField: "player_id",
          cardinality: "many-to-one" as const,
        },
      ],
      zoom: 100,
      pan: { x: 0, y: 0 },
    };

    const mermaid = erdToMermaid(originalState);
    const parsed = mermaidToErd(mermaid);

    // Nodes should match
    expect(parsed.nodes).toHaveLength(2);
    const nodeNames = parsed.nodes!.map((n) => n.id).sort();
    expect(nodeNames).toEqual(["batting", "people"]);

    // Relationship should match
    expect(parsed.relationships).toHaveLength(1);
    expect(parsed.relationships![0].source).toBe("batting");
    expect(parsed.relationships![0].target).toBe("people");
    expect(parsed.relationships![0].sourceField).toBe("player_id");
    expect(parsed.relationships![0].targetField).toBe("player_id");
    expect(parsed.relationships![0].cardinality).toBe("many-to-one");
  });
});
