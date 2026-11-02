// Gate on the built Lakehouse Explorer (spec M19): one self-contained file,
// at most 300 KB, nothing that loads or connects at run time, and no URL
// outside a reviewed allowlist of inert string constants (rules in
// artifact-rules.mjs). Writes the SHA-256 beside the artifact so CI can diff
// both against the committed copies.
import { createHash } from "node:crypto";
import { readFileSync, readdirSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { artifactProblems, sourceProblems } from "./artifact-rules.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const ARTIFACT = join(here, "../../internal/app/dist/lakehouse-explorer.html");
const SOURCE = join(here, "../src");

function sourceFiles(dir) {
  return readdirSync(dir, { withFileTypes: true }).flatMap((e) =>
    e.isDirectory() ? sourceFiles(join(dir, e.name)) : [join(dir, e.name)],
  );
}

const bytes = readFileSync(ARTIFACT);
const problems = [
  ...artifactProblems(bytes.toString("utf8"), bytes.length),
  ...sourceFiles(SOURCE).flatMap((f) => sourceProblems(f, readFileSync(f, "utf8"))),
];

if (problems.length > 0) {
  for (const p of problems) console.error(`check-artifact: ${p}`);
  process.exit(1);
}

const sha = createHash("sha256").update(bytes).digest("hex");
writeFileSync(`${ARTIFACT}.sha256`, `${sha}  lakehouse-explorer.html\n`);
console.log(`check-artifact: ok, ${bytes.length} bytes, sha256 ${sha}`);
