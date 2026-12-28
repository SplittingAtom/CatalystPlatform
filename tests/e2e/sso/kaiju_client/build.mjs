// Bundles harness.ts together with Kaiju's connector OAuth code, read in place
// from a Kaiju checkout (KAIJU_REPO). Nothing is copied into this repository
// and nothing is written into Kaiju's.
import { build } from "esbuild";
import { createRequire } from "node:module";
import path from "node:path";
import process from "node:process";

const kaiju = process.env.KAIJU_REPO;
const out = process.argv[2];
if (!kaiju || !out) {
  console.error("usage: KAIJU_REPO=<kaiju checkout> node build.mjs <out.mjs>");
  process.exit(2);
}
const require = createRequire(import.meta.url);
await build({
  entryPoints: [path.join(import.meta.dirname, "harness.ts")],
  outfile: out,
  bundle: true,
  platform: "node",
  format: "esm",
  target: "node22",
  logLevel: "warning",
  alias: {
    "@kaiju-oauth": path.join(kaiju, "services/server/src/connectors/oauth"),
    "@kaiju/address-policy": path.join(kaiju, "packages/address-policy/src/index.ts"),
    // Kaiju's files import zod; its checkout has no node_modules, so it comes from here.
    zod: path.dirname(require.resolve("zod/package.json")),
  },
});
