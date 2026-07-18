import type { NextConfig } from "next";
import path from "path";

const nextConfig: NextConfig = {
  output: "standalone",
  // Monorepo: @catalyst/ui ships TypeScript source; trace files from the
  // repo root so the standalone output includes workspace packages.
  transpilePackages: ["@catalyst/ui"],
  outputFileTracingRoot: path.join(__dirname, ".."),
};

export default nextConfig;
