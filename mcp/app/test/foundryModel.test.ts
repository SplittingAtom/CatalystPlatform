import { describe, expect, it } from "vitest";
import { applicationsOf, foundryContent, projectsOf, workspacesOf } from "../src/foundry/model";

const ID = "3f2b1c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";

describe("workspacesOf", () => {
  it("keeps valid refs and a distinct display name", () => {
    expect(workspacesOf({ workspaces: [{ ref: "acme", name: "Acme Inc" }, { ref: "beta", name: "beta" }] })).toEqual([
      { ref: "acme", name: "Acme Inc" },
      { ref: "beta", name: "beta" },
    ]);
  });
  it("drops hostile refs and survives junk", () => {
    expect(workspacesOf({ workspaces: [{ ref: "Bad Ref" }, { ref: "-x" }, { ref: "a".repeat(101) }, null, 3, { ref: "ok" }] })).toEqual([{ ref: "ok", name: "ok" }]);
    expect(workspacesOf(null)).toEqual([]);
    expect(workspacesOf({ workspaces: "x" })).toEqual([]);
  });
  it("falls back to the ref for an over-long name", () => {
    expect(workspacesOf({ workspaces: [{ ref: "ok", name: "n".repeat(201) }] })).toEqual([{ ref: "ok", name: "ok" }]);
  });
});

describe("projectsOf", () => {
  it("keeps repo names and the private flag", () => {
    expect(projectsOf({ projects: [{ ref: "site", private: true }, { ref: "Docs_1.x", private: false }] })).toEqual([
      { ref: "site", private: true },
      { ref: "Docs_1.x", private: false },
    ]);
  });
  it("drops dots, slashes and over-long names", () => {
    expect(projectsOf({ projects: [{ ref: "." }, { ref: ".." }, { ref: "a/b" }, { ref: "x".repeat(101) }, { ref: 5 }, { ref: "fine" }] })).toEqual([{ ref: "fine", private: false }]);
    expect(projectsOf(undefined)).toEqual([]);
  });
});

describe("applicationsOf", () => {
  it("keeps only application runtimes with a valid id and status", () => {
    const v = { runtimes: [
      { id: ID, name: "my-app", type: "application", status: "running" },
      { id: ID.toUpperCase(), name: "upper", type: "application", status: "running" },
      { id: "nope", name: "bad-id", type: "application", status: "running" },
      { id: ID.replace("3f", "4f"), name: "agent", type: "agent", status: "running" },
      { id: ID.replace("3f", "5f"), name: "x".repeat(201), type: "application", status: "running" },
      { id: ID.replace("3f", "6f"), name: "badstatus", type: "application", status: "Running!" },
    ] };
    expect(applicationsOf(v)).toEqual([{ id: ID, name: "my-app", status: "running" }]);
    expect(applicationsOf(null)).toEqual([]);
    expect(applicationsOf({ runtimes: [{ id: ID, name: "a", status: "ready", url: "https://circle.app.foundry.example" }] }))
      .toEqual([{ id: ID, name: "a", status: "ready", url: "https://circle.app.foundry.example" }]);
    for (const url of ["http://circle.app.foundry.example", "https://circle.app.foundry.example/x", "https://u:p@h.example", "https://h.example?q=1", 42]) {
      expect(applicationsOf({ runtimes: [{ id: ID, name: "a", status: "ready", url }] })).toEqual([{ id: ID, name: "a", status: "ready" }]);
    }
  });
  it("accepts a result with no type field only when the type is application", () => {
    expect(applicationsOf({ runtimes: [{ id: ID, name: "a", status: "stopped" }] })).toEqual([{ id: ID, name: "a", status: "stopped" }]);
  });
});

describe("foundryContent", () => {
  it("builds the workspace pick", () => {
    expect(foundryContent({ kind: "workspace", workspace: "acme" })).toEqual([
      { type: "text", text: "`acme`" },
      { type: "resource_link", uri: "catalyst://foundry/acme", name: "acme", title: "acme", _meta: { "io.kobe/item-kind": "workspace" } },
    ]);
  });
  it("builds the project pick", () => {
    expect(foundryContent({ kind: "project", workspace: "acme", project: "site" })).toEqual([
      { type: "text", text: "`acme/site`" },
      { type: "resource_link", uri: "catalyst://foundry/acme/site", name: "acme/site", title: "site", _meta: { "io.kobe/item-kind": "project" } },
    ]);
  });
  it("builds the application pick and strips backticks and control characters", () => {
    const c = foundryContent({ kind: "application", workspace: "acme", project: "site", id: ID, name: "my`-app\n\u0007x" });
    expect(c).toEqual([
      { type: "text", text: "application `my-appx` (runtime_id `" + ID + "`) in `acme/site`" },
      { type: "resource_link", uri: `catalyst://foundry/acme/site/${ID}`, name: `acme/site/${ID}`, title: "my-appx", _meta: { "io.kobe/item-kind": "application" } },
    ]);
  });
  it("percent-encodes segments and drops the link past the caps", () => {
    const c = foundryContent({ kind: "project", workspace: "a", project: "x y" });
    expect((c[1] as { uri: string }).uri).toBe("catalyst://foundry/a/x%20y");
    expect(foundryContent({ kind: "project", workspace: "a", project: "é".repeat(400) }).length).toBe(1);
    expect(foundryContent({ kind: "project", workspace: "a", project: "p".repeat(600) }).length).toBe(1);
  });
});
