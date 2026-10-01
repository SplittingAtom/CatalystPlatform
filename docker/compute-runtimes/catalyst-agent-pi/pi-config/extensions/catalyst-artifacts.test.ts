import { test } from "node:test";
import assert from "node:assert/strict";
import { buildArtifact, ARTIFACT_KINDS, MAX_CONTENT_BYTES, type ArtifactParams } from "./catalyst-artifacts.ts";

test("a valid artifact yields a summary text and the artifact in details (content only once)", () => {
  const r = buildArtifact({ kind: "html", title: "Sales chart", content: "<html><body>hi</body></html>" } as ArtifactParams);
  assert.equal(r.content[0].type, "text");
  assert.match((r.content[0] as any).text, /Sales chart/);
  assert.deepEqual(Object.keys(r.details.artifact).sort(), ["bytes", "content", "kind", "language", "title"]);
  assert.equal(r.details.artifact.kind, "html");
  assert.equal(r.details.artifact.bytes, Buffer.byteLength("<html><body>hi</body></html>"));
  assert.equal(r.details.artifact.language, undefined);
});

test("code artifacts carry a language; kind and size are validated", () => {
  const ok = buildArtifact({ kind: "code", title: "q", content: "select 1", language: "sql" } as ArtifactParams);
  assert.equal(ok.details.artifact.language, "sql");
  assert.throws(() => buildArtifact({ kind: "exe", title: "x", content: "y" } as any), /kind must be one of/);
  assert.throws(() => buildArtifact({ kind: "html", title: "", content: "y" } as any), /title/);
  assert.throws(() => buildArtifact({ kind: "html", title: "x", content: "" } as any), /content/);
  assert.throws(() => buildArtifact({ kind: "html", title: "x", content: "z".repeat(MAX_CONTENT_BYTES + 1) } as any), /bytes/);
  assert.deepEqual([...ARTIFACT_KINDS], ["html", "svg", "code", "markdown"]);
});
