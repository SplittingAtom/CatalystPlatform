import { defineConfig } from "vite";
import preact from "@preact/preset-vite";
import { viteSingleFile } from "vite-plugin-singlefile";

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
    rollupOptions: { input: "lakehouse-explorer.html" },
  },
  test: { environment: "happy-dom", globals: true },
});
