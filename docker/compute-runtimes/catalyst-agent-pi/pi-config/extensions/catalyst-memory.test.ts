import { test } from "node:test";
import assert from "node:assert/strict";
import { buildMemory, MAX_TITLE_CHARS } from "./catalyst-memory.ts";

test("remember validates and carries the note in details only", () => {
  const out = buildMemory({ type: "project", title: "  Lake perf ", body: " p95 1 s " });
  assert.deepEqual(out.details, { memory: { type: "project", title: "Lake perf", body: "p95 1 s" } });
  assert.match(out.content[0].text, /Note 'Lake perf' \(project\) handed to the platform/);
  assert.throws(() => buildMemory({ type: "secret" as never, title: "t", body: "b" }), /type must be one of/);
  assert.throws(() => buildMemory({ type: "user", title: "", body: "b" }), /title/);
  assert.throws(() => buildMemory({ type: "user", title: "x".repeat(MAX_TITLE_CHARS + 1), body: "b" }), /title/);
  assert.throws(() => buildMemory({ type: "user", title: "t", body: "   " }), /body/);
});
