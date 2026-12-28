import type { NextConfig } from "next";
import path from "path";

const nextConfig: NextConfig = {
  output: "standalone",
  // Monorepo: @catalyst/ui ships TypeScript source; trace files from the
  // repo root so the standalone output includes workspace packages.
  transpilePackages: ["@catalyst/ui"],
  outputFileTracingRoot: path.join(__dirname, ".."),
  // The MCP sign-in consent page (CAT-356) carries an "Allow" button that
  // hands an application access to a person's data: it must never render
  // inside another site's frame, or a click could be stolen.
  async headers() {
    return [
      {
        source: "/oauth/:path*",
        headers: [
          { key: "Content-Security-Policy", value: "frame-ancestors 'none'" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Referrer-Policy", value: "no-referrer" },
        ],
      },
    ];
  },
};

export default nextConfig;
