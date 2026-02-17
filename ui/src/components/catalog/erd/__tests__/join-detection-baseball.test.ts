import { describe, it, expect } from "vitest";
import {
  detectJoinSuggestions,
  detectAllJoinSuggestions,
  type JoinDetectionTable,
} from "../../../../lib/join-detection";

// Real baseball.mlb table schemas (subset of columns relevant for joins)
const BATTING: JoinDetectionTable = {
  id: "batting",
  tableName: "batting",
  columns: [
    { name: "player_id", type: "string" },
    { name: "year_id", type: "long" },
    { name: "stint", type: "long" },
    { name: "team_id", type: "string" },
    { name: "lg_id", type: "string" },
    { name: "g", type: "long" },
    { name: "ab", type: "long" },
    { name: "h", type: "long" },
    { name: "hr", type: "long" },
  ],
};

const PEOPLE: JoinDetectionTable = {
  id: "people",
  tableName: "people",
  columns: [
    { name: "id", type: "long" },
    { name: "player_id", type: "string" },
    { name: "birth_year", type: "long" },
    { name: "name_first", type: "string" },
    { name: "name_last", type: "string" },
    { name: "debut", type: "date" },
  ],
};

const TEAMS: JoinDetectionTable = {
  id: "teams",
  tableName: "teams",
  columns: [
    { name: "year_id", type: "long" },
    { name: "lg_id", type: "string" },
    { name: "team_id", type: "string" },
    { name: "franch_id", type: "string" },
    { name: "name", type: "string" },
  ],
};

const PITCHING: JoinDetectionTable = {
  id: "pitching",
  tableName: "pitching",
  columns: [
    { name: "player_id", type: "string" },
    { name: "year_id", type: "long" },
    { name: "stint", type: "long" },
    { name: "team_id", type: "string" },
    { name: "lg_id", type: "string" },
    { name: "w", type: "long" },
    { name: "era", type: "double" },
  ],
};

const FIELDING: JoinDetectionTable = {
  id: "fielding",
  tableName: "fielding",
  columns: [
    { name: "player_id", type: "string" },
    { name: "year_id", type: "long" },
    { name: "stint", type: "long" },
    { name: "team_id", type: "string" },
    { name: "lg_id", type: "string" },
    { name: "pos", type: "string" },
    { name: "g", type: "long" },
  ],
};

const SALARIES: JoinDetectionTable = {
  id: "salaries",
  tableName: "salaries",
  columns: [
    { name: "year_id", type: "long" },
    { name: "team_id", type: "string" },
    { name: "lg_id", type: "string" },
    { name: "player_id", type: "string" },
    { name: "salary", type: "long" },
  ],
};

describe("detectJoinSuggestions - baseball data", () => {
  it("detects player_id join between batting and people (high confidence)", () => {
    const suggestions = detectJoinSuggestions(BATTING, PEOPLE);
    const highConf = suggestions.filter((s) => s.confidence === "high");

    const playerJoin = highConf.find(
      (s) => s.leftColumn === "player_id" && s.rightColumn === "player_id"
    );
    expect(playerJoin).toBeDefined();
    expect(playerJoin!.confidence).toBe("high");
  });

  it("detects shared columns between batting and teams", () => {
    const suggestions = detectJoinSuggestions(BATTING, TEAMS);

    // team_id should be high confidence (it's an ID column)
    const teamJoin = suggestions.find(
      (s) => s.leftColumn === "team_id" && s.rightColumn === "team_id"
    );
    expect(teamJoin).toBeDefined();
    expect(teamJoin!.confidence).toBe("high");

    // year_id should also be detected
    const yearJoin = suggestions.find(
      (s) => s.leftColumn === "year_id" && s.rightColumn === "year_id"
    );
    expect(yearJoin).toBeDefined();

    // lg_id should also be detected
    const lgJoin = suggestions.find(
      (s) => s.leftColumn === "lg_id" && s.rightColumn === "lg_id"
    );
    expect(lgJoin).toBeDefined();
  });

  it("detects many shared columns between batting and pitching", () => {
    const suggestions = detectJoinSuggestions(BATTING, PITCHING);

    // Both tables share: player_id, year_id, stint, team_id, lg_id
    const matchedColumns = suggestions.map((s) => s.leftColumn);
    expect(matchedColumns).toContain("player_id");
    expect(matchedColumns).toContain("team_id");
    expect(matchedColumns).toContain("lg_id");
    expect(matchedColumns).toContain("year_id");
  });

  it("returns high-confidence suggestions before medium-confidence", () => {
    const suggestions = detectJoinSuggestions(BATTING, TEAMS);
    let lastConfidence: string | null = null;

    for (const s of suggestions) {
      if (lastConfidence === "medium") {
        // Once we see medium, we should not see high again
        expect(s.confidence).not.toBe("high");
      }
      lastConfidence = s.confidence;
    }
  });

  it("handles tables with no common columns", () => {
    const unrelated: JoinDetectionTable = {
      id: "unrelated",
      tableName: "unrelated",
      columns: [
        { name: "foo", type: "string" },
        { name: "bar", type: "long" },
      ],
    };

    const suggestions = detectJoinSuggestions(BATTING, unrelated);
    expect(suggestions).toHaveLength(0);
  });

  it("handles empty columns gracefully", () => {
    const empty: JoinDetectionTable = {
      id: "empty",
      tableName: "empty",
      columns: [],
    };

    expect(detectJoinSuggestions(BATTING, empty)).toEqual([]);
    expect(detectJoinSuggestions(empty, BATTING)).toEqual([]);
  });
});

describe("detectAllJoinSuggestions - baseball data", () => {
  it("finds relationships when adding batting to canvas with people and teams", () => {
    const suggestions = detectAllJoinSuggestions(BATTING, [PEOPLE, TEAMS]);

    // Should find player_id join with people
    const playerJoin = suggestions.find(
      (s) =>
        s.rightTableId === "people" &&
        s.leftColumn === "player_id" &&
        s.rightColumn === "player_id"
    );
    expect(playerJoin).toBeDefined();

    // Should find team_id join with teams
    const teamJoin = suggestions.find(
      (s) =>
        s.rightTableId === "teams" &&
        s.leftColumn === "team_id" &&
        s.rightColumn === "team_id"
    );
    expect(teamJoin).toBeDefined();
  });

  it("finds relationships when adding salaries to full canvas", () => {
    const existingTables = [BATTING, PEOPLE, TEAMS, PITCHING];
    const suggestions = detectAllJoinSuggestions(SALARIES, existingTables);

    // salaries should match player_id, year_id, team_id, lg_id against most tables
    expect(suggestions.length).toBeGreaterThan(0);

    const playerMatches = suggestions.filter(
      (s) => s.leftColumn === "player_id" || s.rightColumn === "player_id"
    );
    // Should match batting, people, pitching
    expect(playerMatches.length).toBeGreaterThanOrEqual(3);
  });

  it("skips self-comparison", () => {
    const suggestions = detectAllJoinSuggestions(BATTING, [BATTING, PEOPLE]);
    const selfJoins = suggestions.filter(
      (s) => s.leftTableId === "batting" && s.rightTableId === "batting"
    );
    expect(selfJoins).toHaveLength(0);
  });

  it("handles null/undefined columns gracefully", () => {
    const badTable = { id: "bad", tableName: "bad", columns: null } as unknown as JoinDetectionTable;
    expect(detectAllJoinSuggestions(badTable, [BATTING])).toEqual([]);
    expect(detectAllJoinSuggestions(BATTING, [badTable])).toEqual([]);
  });
});
