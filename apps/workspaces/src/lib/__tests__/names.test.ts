import { describe, expect, test } from "vitest";
import { projectNameError, workspaceNameError } from "../names";

describe("workspaceNameError mirrors compute's WorkspaceCreate", () => {
  test.each(["ab", "data-team", "a1", "a" + "b".repeat(39)])("accepts %s", (n) =>
    expect(workspaceNameError(n)).toBeNull());
  test.each(["", "a", "1team", "-team", "Team", "my team", "a_b", "a" + "b".repeat(40)])("rejects %j", (n) =>
    expect(workspaceNameError(n)).toBeTruthy());
});

describe("projectNameError mirrors compute's ProjectCreate", () => {
  test.each(["x", "My.Repo_1-a", "...", "a".repeat(100)])("accepts %s", (n) =>
    expect(projectNameError(n)).toBeNull());
  test.each(["", ".", "..", "a b", "a/b", "caf\u00e9", "a".repeat(101)])("rejects %j", (n) =>
    expect(projectNameError(n)).toBeTruthy());
});
