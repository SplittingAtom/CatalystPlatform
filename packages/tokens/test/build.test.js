import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const pkgRoot = join(dirname(fileURLToPath(import.meta.url)), "..");
const dist = (...p) => join(pkgRoot, "dist", ...p);

/**
 * Parse CSS custom property declarations inside a selector block.
 * Returns { "--var-name": "value", ... }
 */
function parseVarBlock(css, selector) {
  const start = css.indexOf(`${selector} {`);
  assert.notEqual(start, -1, `selector "${selector}" not found`);
  const open = css.indexOf("{", start);
  const close = css.indexOf("}", open);
  const body = css.slice(open + 1, close);
  const vars = {};
  for (const match of body.matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)) {
    vars[match[1]] = match[2].trim();
  }
  return vars;
}

const THEMES = ["dark", "light", "tokyo-night"];
const LEGACY_SELECTORS = { light: ":root", dark: ".dark", "tokyo-night": ".tokyo-night" };

test("all consumer outputs exist (ac-2)", () => {
  const expected = [
    // JupyterLab is built first (default editor per v1 decisions)
    ...THEMES.map((t) => dist("jupyterlab", `catalyst-${t}.css`)),
    dist("web", "index.css"),
    dist("web", "variables.css"),
    dist("web", "tailwind.css"),
    ...THEMES.map((t) => dist("vscode", `catalyst-${t}-color-theme.json`)),
    ...THEMES.map((t) => dist("xterm", `catalyst-${t}.json`)),
    dist("xterm", "index.js"),
    ...THEMES.map((t) => dist("echarts", `catalyst-${t}.json`)),
    ...THEMES.map((t) => dist("codemirror", `catalyst-${t}.json`)),
  ];
  for (const file of expected) {
    assert.ok(existsSync(file), `missing output: ${file}`);
  }
});

test("web variables.css reproduces every legacy CSS variable exactly (ac-3 regression guard)", () => {
  const legacy = readFileSync(join(pkgRoot, "test", "fixtures", "legacy-globals.css"), "utf8");
  const generated = readFileSync(dist("web", "index.css"), "utf8");

  for (const [theme, selector] of Object.entries(LEGACY_SELECTORS)) {
    const legacyVars = parseVarBlock(legacy, selector);
    const generatedVars = parseVarBlock(generated, selector);
    for (const [name, value] of Object.entries(legacyVars)) {
      assert.equal(
        generatedVars[name],
        value,
        `${theme} ${selector} ${name}: expected "${value}", got "${generatedVars[name]}"`
      );
    }
  }
});

test("web tailwind theme block maps semantic tokens for Tailwind v4", () => {
  const generated = readFileSync(dist("web", "index.css"), "utf8");
  assert.match(generated, /@theme inline \{/);
  for (const line of [
    "--color-background: var(--background);",
    "--color-primary: var(--primary);",
    "--color-sidebar-accent-foreground: var(--sidebar-accent-foreground);",
    "--font-sans: var(--font-outfit);",
    "--font-mono: var(--font-jetbrains-mono);",
    "--radius-sm: calc(var(--radius) - 2px);",
    "--radius-4xl: calc(var(--radius) + 16px);",
    "--glow-md: 0 0 16px var(--glow-color), 0 0 8px var(--glow-color);",
  ]) {
    assert.ok(generated.includes(line), `tailwind theme block missing: ${line}`);
  }
});

test("web css exposes new status color tokens", () => {
  const generated = readFileSync(dist("web", "index.css"), "utf8");
  const darkVars = parseVarBlock(generated, ".dark");
  assert.equal(darkVars["--status-success"], "#66bb6a");
  assert.equal(darkVars["--status-error"], "#ef5350");
  assert.match(generated, /--color-status-success: var\(--status-success\);/);
});

test("xterm themes match the legacy terminal palettes", () => {
  const dark = JSON.parse(readFileSync(dist("xterm", "catalyst-dark.json"), "utf8"));
  assert.equal(dark.background, "#1e1e1e");
  assert.equal(dark.foreground, "#d4d4d4");
  assert.equal(dark.selectionBackground, "#264f7880");
  assert.equal(dark.brightCyan, "#4ec9b0");

  const light = JSON.parse(readFileSync(dist("xterm", "catalyst-light.json"), "utf8"));
  assert.equal(light.background, "#ffffff");
  assert.equal(light.magenta, "#bc05bc");

  const tokyo = JSON.parse(readFileSync(dist("xterm", "catalyst-tokyo-night.json"), "utf8"));
  assert.equal(tokyo.background, "#1a1b26");
  assert.equal(tokyo.cursor, "#7aa2f7");
  assert.equal(tokyo.brightGreen, "#b9f27c");
});

test("echarts themes match the legacy chart palettes and chrome", () => {
  const dark = JSON.parse(readFileSync(dist("echarts", "catalyst-dark.json"), "utf8"));
  assert.deepEqual(dark.color.slice(0, 3), ["#4fc3f7", "#66bb6a", "#ffa726"]);
  assert.equal(dark.color.length, 9);
  assert.equal(dark.backgroundColor, "transparent");
  assert.equal(dark.textStyle.color, "#c8d2e0");
  assert.equal(dark.tooltip.backgroundColor, "rgba(12, 15, 24, 0.95)");
  assert.equal(dark.xAxis.axisLine.lineStyle.color, "rgba(79, 195, 247, 0.15)");

  const light = JSON.parse(readFileSync(dist("echarts", "catalyst-light.json"), "utf8"));
  assert.deepEqual(light.color.slice(0, 2), ["#5470c6", "#91cc75"]);
  assert.equal(light.textStyle.color, "#374151");

  const tokyo = JSON.parse(readFileSync(dist("echarts", "catalyst-tokyo-night.json"), "utf8"));
  assert.equal(tokyo.color[0], "#7aa2f7");
  assert.equal(tokyo.xAxis.splitLine.lineStyle.color, "#292e42");
});

test("vscode themes are structurally valid and wear Catalyst colors", () => {
  const dark = JSON.parse(readFileSync(dist("vscode", "catalyst-dark-color-theme.json"), "utf8"));
  assert.equal(dark.type, "dark");
  assert.equal(dark.colors["editor.background"], "#06080e");
  assert.equal(dark.colors["button.background"], "#4fc3f7");
  assert.equal(dark.colors["terminal.ansiBrightCyan"], "#4ec9b0");
  assert.ok(Array.isArray(dark.tokenColors) && dark.tokenColors.length > 5);

  const light = JSON.parse(readFileSync(dist("vscode", "catalyst-light-color-theme.json"), "utf8"));
  assert.equal(light.type, "light");
  assert.equal(light.colors["editor.background"], "#f0f2f5");

  const tokyo = JSON.parse(readFileSync(dist("vscode", "catalyst-tokyo-night-color-theme.json"), "utf8"));
  assert.equal(tokyo.type, "dark");
  assert.equal(tokyo.colors["editor.background"], "#0f1019");
});

test("jupyterlab css maps tokens onto --jp-* variables", () => {
  const dark = readFileSync(dist("jupyterlab", "catalyst-dark.css"), "utf8");
  for (const line of [
    "--jp-layout-color0: #06080e;",
    "--jp-layout-color1: #0c0f18;",
    "--jp-brand-color1: #4fc3f7;",
    "--jp-error-color1: #ef5350;",
    "--jp-ui-font-color1: #c8d2e0;",
  ]) {
    assert.ok(dark.includes(line), `jupyterlab dark css missing: ${line}`);
  }
  assert.match(dark, /--jp-ui-font-family:.*Outfit/);
  assert.match(dark, /--jp-code-font-family:.*JetBrains Mono/);

  const light = readFileSync(dist("jupyterlab", "catalyst-light.css"), "utf8");
  assert.ok(light.includes("--jp-layout-color0: #f0f2f5;"));
});

test("codemirror palettes carry the extracted tokyo-night syntax colors", () => {
  const tokyo = JSON.parse(readFileSync(dist("codemirror", "catalyst-tokyo-night.json"), "utf8"));
  assert.equal(tokyo.syntax.comment, "#565f89");
  assert.equal(tokyo.syntax.keyword, "#bb9af7");
  assert.equal(tokyo.syntax.string, "#9ece6a");
  assert.equal(tokyo.editor.background, "#1a1b26");
  assert.equal(tokyo.editor.activeLine, "#1e202e");

  const dark = JSON.parse(readFileSync(dist("codemirror", "catalyst-dark.json"), "utf8"));
  assert.ok(dark.syntax.keyword, "dark syntax palette present");
});

test("token sources use semantic names only — no raw scale names (ac-1)", () => {
  const files = [
    join(pkgRoot, "tokens", "base.json"),
    ...THEMES.map((t) => join(pkgRoot, "tokens", "themes", `${t}.json`)),
  ];
  const forbidden =
    /"(?:gray|grey|slate|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)-?[0-9]{2,3}"\s*:/;
  const collectKeys = (obj, keys = []) => {
    for (const [key, value] of Object.entries(obj)) {
      if (key.startsWith("$")) continue;
      keys.push(key);
      if (value && typeof value === "object" && !Array.isArray(value)) collectKeys(value, keys);
    }
    return keys;
  };
  for (const file of files) {
    const raw = readFileSync(file, "utf8");
    assert.ok(!forbidden.test(raw), `${file} contains a raw scale name`);
    const keys = collectKeys(JSON.parse(raw));
    for (const key of keys) {
      assert.ok(
        !/^(?:gray|grey|slate|zinc|neutral|stone)[0-9]*$/.test(key),
        `${file}: non-semantic key "${key}"`
      );
    }
  }
});

test("generated web css is synced into the UI app (interim wiring until monorepo workspaces)", () => {
  const synced = join(pkgRoot, "..", "..", "ui", "src", "styles", "catalyst-tokens.css");
  assert.ok(existsSync(synced), "ui/src/styles/catalyst-tokens.css missing — run npm run build");
  const distCss = readFileSync(dist("web", "index.css"), "utf8");
  const syncedCss = readFileSync(synced, "utf8");
  assert.equal(syncedCss, distCss, "synced UI copy is stale — run npm run build in packages/tokens");
});
