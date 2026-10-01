import { defineConfig } from "vitest/config";
import path from "path";

// Pure-lib + server-render tests for the Foundry app (no DOM environment:
// components are checked with renderToStaticMarkup, like packages/ui).
export default defineConfig({
  resolve: { alias: { "@": path.resolve(__dirname, "src") } },
  test: { include: ["src/**/__tests__/**/*.test.{ts,tsx}"], environment: "node" },
});
