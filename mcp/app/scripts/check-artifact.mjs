// Gate on every built MCP App (spec M19): one self-contained file each,
// at most 3 MB (raised from 300 KB, CAT-296), nothing that loads or connects at run time, and no URL
// outside a reviewed allowlist of inert string constants (rules in
// artifact-rules.mjs). Writes the SHA-256 beside the artifact so CI can diff
// both against the committed copies.
import { createHash } from "node:crypto";
import { readFileSync, readdirSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { artifactProblems, sourceProblems } from "./artifact-rules.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const DIST = join(here, "../../internal/app/dist");
const ARTIFACTS = [
  "lakehouse-explorer.html", "lakehouse-picker.html", "lake-query.html", "storage.html",
  "workspace-picker.html", "foundry-cluster-stats.html", "foundry-containers.html", "foundry-runtimes.html",
  "application-picker.html",
];
const SOURCE = join(here, "../src");
// Artifacts that bundle ECharts and get the narrow charts allowance (artifact-rules.mjs).
const CHART_ARTIFACTS = new Set(["lake-query.html"]);

function sourceFiles(dir) {
  return readdirSync(dir, { withFileTypes: true }).flatMap((e) =>
    e.isDirectory() ? sourceFiles(join(dir, e.name)) : [join(dir, e.name)],
  );
}

const problems = sourceFiles(SOURCE).flatMap((f) => sourceProblems(f, readFileSync(f, "utf8")));
const built = ARTIFACTS.map((name) => {
  const bytes = readFileSync(join(DIST, name));
  problems.push(...artifactProblems(bytes.toString("utf8"), bytes.length, { charts: CHART_ARTIFACTS.has(name) }).map((p) => `${name}: ${p}`));
  return { name, bytes };
});

if (problems.length > 0) {
  for (const p of problems) console.error(`check-artifact: ${p}`);
  process.exit(1);
}

for (const { name, bytes } of built) {
  const sha = createHash("sha256").update(bytes).digest("hex");
  writeFileSync(join(DIST, `${name}.sha256`), `${sha}  ${name}\n`);
  console.log(`check-artifact: ok, ${name} ${bytes.length} bytes, sha256 ${sha}`);
}
