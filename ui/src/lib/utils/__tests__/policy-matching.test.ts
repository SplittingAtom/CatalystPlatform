import { describe, it, expect } from "vitest";
import { matchesPattern, filterPoliciesForNode } from "../policy-matching";
import type { DataPolicy } from "@/types/data-policies";

// ---------------------------------------------------------------------------
// matchesPattern
// ---------------------------------------------------------------------------
describe("matchesPattern", () => {
  it("matches wildcard * against any value", () => {
    expect(matchesPattern("*", "anything")).toBe(true);
    expect(matchesPattern("*", "")).toBe(true);
    expect(matchesPattern("*", "baseball")).toBe(true);
  });

  it("matches exact strings", () => {
    expect(matchesPattern("baseball", "baseball")).toBe(true);
    expect(matchesPattern("baseball", "football")).toBe(false);
    expect(matchesPattern("baseball", "")).toBe(false);
  });

  it("matches prefix* patterns", () => {
    expect(matchesPattern("mlb_*", "mlb_raw")).toBe(true);
    expect(matchesPattern("mlb_*", "mlb_cleaned")).toBe(true);
    expect(matchesPattern("mlb_*", "mlb_")).toBe(true);
    expect(matchesPattern("mlb_*", "nfl_raw")).toBe(false);
    expect(matchesPattern("mlb_*", "mlb")).toBe(false);
  });

  it("matches *suffix patterns", () => {
    expect(matchesPattern("*_raw", "mlb_raw")).toBe(true);
    expect(matchesPattern("*_raw", "nfl_raw")).toBe(true);
    expect(matchesPattern("*_raw", "mlb_cleaned")).toBe(false);
  });

  it("matches infix* patterns (pre*suf)", () => {
    expect(matchesPattern("mlb_*_data", "mlb_raw_data")).toBe(true);
    expect(matchesPattern("mlb_*_data", "mlb_cleaned_data")).toBe(true);
    expect(matchesPattern("mlb_*_data", "mlb_data")).toBe(false);
    expect(matchesPattern("mlb_*_data", "nfl_raw_data")).toBe(false);
  });

  it("handles multiple wildcards", () => {
    expect(matchesPattern("*base*", "baseball")).toBe(true);
    expect(matchesPattern("*base*", "database")).toBe(true);
    expect(matchesPattern("*base*", "football")).toBe(false);
  });

  it("escapes regex special characters in patterns", () => {
    expect(matchesPattern("file.txt", "file.txt")).toBe(true);
    expect(matchesPattern("file.txt", "filextxt")).toBe(false);
    expect(matchesPattern("file.*", "file.txt")).toBe(true);
    expect(matchesPattern("file.*", "file_txt")).toBe(false);
  });
});

// ---------------------------------------------------------------------------
// filterPoliciesForNode
// ---------------------------------------------------------------------------

function makePolicy(
  overrides: Partial<DataPolicy> & Pick<DataPolicy, "catalog_pattern" | "namespace_pattern" | "table_pattern">
): DataPolicy {
  return {
    id: "test-id",
    name: "test-policy",
    policy_type: "access",
    effect: "deny",
    priority: 0,
    is_enabled: true,
    principals: [],
    masking_columns: [],
    masking_config: {},
    created_at: "",
    updated_at: "",
    ...overrides,
  };
}

describe("filterPoliciesForNode", () => {
  const policies: DataPolicy[] = [
    makePolicy({ id: "1", name: "all-tables", catalog_pattern: "*", namespace_pattern: "*", table_pattern: "*" }),
    makePolicy({ id: "2", name: "baseball-only", catalog_pattern: "baseball", namespace_pattern: "*", table_pattern: "*" }),
    makePolicy({ id: "3", name: "mlb-raw-ns", catalog_pattern: "baseball", namespace_pattern: "mlb_raw", table_pattern: "*" }),
    makePolicy({ id: "4", name: "batting-table", catalog_pattern: "baseball", namespace_pattern: "mlb_raw", table_pattern: "batting" }),
    makePolicy({ id: "5", name: "sales-prefix", catalog_pattern: "sales", namespace_pattern: "q*", table_pattern: "*" }),
  ];

  it("filters at catalog level (returns all policies matching catalog)", () => {
    const result = filterPoliciesForNode(policies, "baseball");
    expect(result.map((p) => p.id)).toEqual(["1", "2", "3", "4"]);
  });

  it("filters at namespace level", () => {
    const result = filterPoliciesForNode(policies, "baseball", "mlb_raw");
    expect(result.map((p) => p.id)).toEqual(["1", "2", "3", "4"]);
  });

  it("filters at namespace level - non-matching namespace", () => {
    const result = filterPoliciesForNode(policies, "baseball", "nfl");
    expect(result.map((p) => p.id)).toEqual(["1", "2"]);
  });

  it("filters at table level", () => {
    const result = filterPoliciesForNode(policies, "baseball", "mlb_raw", "batting");
    expect(result.map((p) => p.id)).toEqual(["1", "2", "3", "4"]);
  });

  it("filters at table level - non-matching table", () => {
    const result = filterPoliciesForNode(policies, "baseball", "mlb_raw", "pitching");
    expect(result.map((p) => p.id)).toEqual(["1", "2", "3"]);
  });

  it("returns empty for non-matching catalog", () => {
    const result = filterPoliciesForNode(policies, "analytics");
    expect(result.map((p) => p.id)).toEqual(["1"]);
  });

  it("handles prefix wildcard in namespace pattern", () => {
    const result = filterPoliciesForNode(policies, "sales", "q1_2025");
    expect(result.map((p) => p.id)).toEqual(["1", "5"]);
  });

  it("returns empty array when no policies provided", () => {
    const result = filterPoliciesForNode([], "baseball");
    expect(result).toEqual([]);
  });
});
