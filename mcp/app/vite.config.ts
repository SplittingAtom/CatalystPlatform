import { defineConfig } from "vite";
import preact from "@preact/preset-vite";
import { viteSingleFile } from "vite-plugin-singlefile";

const ENTRIES: Record<string, string> = {
  explorer: "lakehouse-explorer.html",
  picker: "lakehouse-picker.html",
  query: "lake-query.html",
  workspace: "workspace-picker.html",
  stats: "foundry-cluster-stats.html",
  containers: "foundry-containers.html",
  storage: "storage.html",
  runtimes: "foundry-runtimes.html",
  apps: "application-picker.html",
};

// One self-contained HTML file (spec M19): every script and style inlined, no
// external origins. Output lands where catalyst-mcp embeds it (go:embed).
export default defineConfig({
  plugins: [preact(), viteSingleFile()],
  build: {
    outDir: "../internal/app/dist",
    emptyOutDir: false,
    target: "es2022",
    // The preload polyfill fetch()es module URLs; a single inlined file needs none.
    modulePreload: { polyfill: false },
    // One app per build (APP=explorer|picker|query|workspace); `npm run build` runs all four.
    rollupOptions: { input: ENTRIES[process.env.APP ?? "explorer"] ?? ENTRIES.explorer },
  },
  test: { environment: "happy-dom", globals: true },
});
