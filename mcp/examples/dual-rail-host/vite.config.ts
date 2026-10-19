import { defineConfig } from "vite";
import { viteSingleFile } from "vite-plugin-singlefile";

// Two single-file pages: the host (index.html) and the sandbox proxy
// (sandbox.html), served on different ports for origin isolation.
const INPUT = process.env.INPUT;
if (!INPUT) throw new Error("INPUT environment variable is not set");

export default defineConfig({
  plugins: [viteSingleFile()],
  build: { rollupOptions: { input: INPUT }, outDir: "dist", emptyOutDir: false, target: "es2022" },
});
