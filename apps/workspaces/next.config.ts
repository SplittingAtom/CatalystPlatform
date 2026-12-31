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
  // No page may render inside another site's frame, where a click could be
  // stolen (CAT-363). The portal frames Runtimes, which are on their own hosts;
  // nothing frames the portal.
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "Content-Security-Policy", value: "frame-ancestors 'none'" },
          { key: "X-Frame-Options", value: "DENY" },
        ],
      },
    ];
  },
};

export default nextConfig;
