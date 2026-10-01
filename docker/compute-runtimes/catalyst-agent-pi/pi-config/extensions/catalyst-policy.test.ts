import { test } from "node:test";
import assert from "node:assert/strict";
import { decide, isLakeWrite, globToRegExp, normalizeMode, type Policy } from "./catalyst-policy.ts";

const RO = { readOnlyHint: true, destructiveHint: false, openWorldHint: false };
const base = (over: Partial<Policy> = {}): Policy => ({ mode: "ask-on-write", rules: [], ...over });

test("ask-on-write: read-only runs, writes ask, missing hints are risky", () => {
  assert.equal(decide(base(), "read", {}, RO).action, "allow");
  assert.equal(decide(base(), "bash", { command: "ls" }, undefined).action, "ask");
  const d = decide(base(), "mcp__x__thing", {}, undefined);
  assert.deepEqual([d.risk.destructive, d.risk.openWorld, d.risk.hintsPresent], [true, true, false]);
});

test("ask-all asks even for read-only; auto runs only allow-listed", () => {
  assert.equal(decide(base({ mode: "ask-all" }), "read", {}, RO).action, "ask");
  assert.equal(decide(base({ mode: "auto" }), "read", {}, RO).action, "ask");
  const allowRead = base({ mode: "auto", rules: [{ scope: "user", effect: "allow", tool_glob: "read" }] });
  assert.equal(decide(allowRead, "read", {}, RO).action, "allow");
  assert.equal(decide(allowRead, "write", {}, undefined).action, "ask");
});

test("lake write ask floor beats every mode and allow rule", () => {
  const p = base({ mode: "auto", rules: [{ scope: "user", effect: "allow", tool_glob: "mcp__catalyst__query_sql" }] });
  assert.equal(decide(p, "mcp__catalyst__query_sql", { sql: "INSERT INTO a.b.c VALUES (1)" }, RO).action, "ask");
  assert.equal(decide(p, "mcp__catalyst__query_sql", { sql: "select 1" }, RO).action, "allow");
  assert.equal(decide({ ...p, headless: true }, "mcp__catalyst__query_sql", { sql: "drop table x" }, RO).action, "deny");
  assert.ok(isLakeWrite("query_sql", { sql: "-- c\n WITH t AS (select 1) INSERT INTO x SELECT * FROM t" }));
  assert.ok(!isLakeWrite("query_sql", { sql: "select count(*) from a.b.c" }));
  assert.ok(!isLakeWrite("bash", { command: "insert" }));
});

test("platform deny > workspace deny/ask > user allow", () => {
  const p = base({ rules: [
    { scope: "platform", effect: "deny", tool_glob: "bash", arg_pattern: "rm -rf" },
    { scope: "workspace", effect: "deny", tool_glob: "write" },
    { scope: "workspace", effect: "ask", tool_glob: "edit" },
    { scope: "user", effect: "allow", tool_glob: "*" },
  ]});
  assert.equal(decide(p, "bash", { command: "rm -rf /" }, undefined).action, "deny");
  assert.equal(decide(p, "bash", { command: "ls" }, undefined).action, "allow");
  assert.equal(decide(p, "write", {}, undefined).action, "deny");
  assert.equal(decide(p, "edit", {}, undefined).action, "ask");
  assert.equal(decide({ ...p, headless: true }, "edit", {}, undefined).action, "deny");
});

test("user rules cannot deny and headless never asks", () => {
  const p = base({ rules: [{ scope: "user", effect: "deny", tool_glob: "bash" }] });
  assert.equal(decide(p, "bash", {}, undefined).action, "ask"); // a user 'deny' is ignored (rules are allow-only)
  assert.equal(decide({ ...base(), headless: true }, "bash", {}, undefined).action, "deny");
  assert.equal(decide({ ...base({ mode: "auto" }), headless: true }, "read", {}, RO).action, "deny");
});

test("globs, arg patterns and broken patterns", () => {
  assert.ok(globToRegExp("mcp__catalyst__*").test("mcp__catalyst__query_sql"));
  assert.ok(!globToRegExp("mcp__catalyst__*").test("mcp__other__x"));
  const p = base({ rules: [{ scope: "user", effect: "allow", tool_glob: "bash", arg_pattern: '"command":"ls' }] });
  assert.equal(decide(p, "bash", { command: "ls -la" }, undefined).action, "allow");
  assert.equal(decide(p, "bash", { command: "rm x" }, undefined).action, "ask");
  const broken = base({ rules: [{ scope: "user", effect: "allow", tool_glob: "bash", arg_pattern: "(" }] });
  assert.equal(decide(broken, "bash", { command: "ls" }, undefined).action, "ask");
  assert.equal(normalizeMode("bypass"), "ask-on-write");
});

test("Pi built-ins without annotations: read/grep/find/ls run in ask-on-write, bash/write/edit ask, unknown stays risky", () => {
  for (const t of ["read", "grep", "find", "ls"]) {
    const d = decide(base(), t, { path: "/x" }, undefined);
    assert.equal(d.action, "allow", t);
    assert.deepEqual([d.risk.readOnly, d.risk.destructive, d.risk.hintsPresent], [true, false, true], t);
  }
  for (const t of ["bash", "write", "edit", "powershell"]) assert.equal(decide(base(), t, {}, undefined).action, "ask", t);
  assert.equal(decide(base({ mode: "ask-all" }), "read", {}, undefined).action, "ask"); // ask-all still asks
  const unknown = decide(base(), "mystery", {}, undefined);
  assert.deepEqual([unknown.action, unknown.risk.hintsPresent], ["ask", false]);
  // MCP annotations, when present, win over the built-in table
  assert.equal(decide(base(), "read", {}, { readOnlyHint: false }).action, "ask");
});
