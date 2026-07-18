import type { NextConfig } from "next";
import path from "path";

const repoRoot = path.join(__dirname, "..", "..");

const nextConfig: NextConfig = {
  output: "standalone",
  transpilePackages: ["@catalyst/ui"],
  outputFileTracingRoot: repoRoot,
  // Monorepo: the app imports shared CSS (packages/tokens) and TS
  // (packages/ui) from sibling packages, so the compile root is the repo.
  turbopack: {
    root: repoRoot,
  },
};

export default nextConfig;
