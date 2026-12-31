import type { NextConfig } from "next";
import path from "path";

const nextConfig: NextConfig = {
  output: "standalone",
  // Monorepo: @catalyst/ui ships TypeScript source; trace files from the
  // repo root so the standalone output includes workspace packages.
  transpilePackages: ["@catalyst/ui"],
  outputFileTracingRoot: path.join(__dirname, ".."),
  // No page may render inside another site's frame, where a click could be
  // stolen (CAT-363). Nothing embeds the console, so no origin is let in; one
  // that has to is named here.
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "Content-Security-Policy", value: "frame-ancestors 'none'" },
          { key: "X-Frame-Options", value: "DENY" },
        ],
      },
      // The MCP sign-in consent page (CAT-356): its address carries the
      // request of the application that asks for access.
      {
        source: "/oauth/:path*",
        headers: [{ key: "Referrer-Policy", value: "no-referrer" }],
      },
    ];
  },
};

export default nextConfig;
