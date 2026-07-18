/**
 * Style Dictionary pipeline: tokens/*.json -> dist/<consumer>/ outputs.
 *
 * Per theme (dark is canonical; light and tokyo-night are siblings) a
 * Style Dictionary instance resolves base + theme sources, then custom
 * formats emit each consumer target. The web bundle (Tailwind v4 preset +
 * variables.css) is composed across all three themes afterwards and synced
 * into ui/src/styles/ (interim wiring until the monorepo workspace
 * restructure lets the app depend on @catalyst/tokens directly).
 */
import StyleDictionary from "style-dictionary";
import { mkdir, writeFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { tokenMap } from "./lib.js";
import { tailwindTheme, webIndexFile, webVariablesBlock, webVariablesFile } from "./formats/web.js";
import { xtermIndex, xtermTheme } from "./formats/xterm.js";
import { echartsTheme } from "./formats/echarts.js";
import { vscodeTheme } from "./formats/vscode.js";
import { jupyterlabTheme } from "./formats/jupyterlab.js";
import { codemirrorPalette } from "./formats/codemirror.js";

const pkgRoot = join(dirname(fileURLToPath(import.meta.url)), "..");
const THEMES = ["dark", "light", "tokyo-night"];
const WEB_SELECTORS = { light: ":root", dark: ".dark", "tokyo-night": ".tokyo-night" };

const capturedTokens = new Map();
const json = (value) => `${JSON.stringify(value, null, 2)}\n`;

StyleDictionary.registerFormat({
  name: "catalyst/resolved-tokens",
  format: ({ dictionary, file }) => {
    const tokens = tokenMap(dictionary);
    capturedTokens.set(file.options.theme, tokens);
    return json(Object.fromEntries(tokens));
  },
});

StyleDictionary.registerFormat({
  name: "catalyst/jupyterlab",
  format: ({ dictionary, file }) => jupyterlabTheme(file.options.theme, tokenMap(dictionary)),
});

StyleDictionary.registerFormat({
  name: "catalyst/vscode",
  format: ({ dictionary, file }) => json(vscodeTheme(file.options.theme, tokenMap(dictionary))),
});

StyleDictionary.registerFormat({
  name: "catalyst/xterm",
  format: ({ dictionary }) => json(xtermTheme(tokenMap(dictionary))),
});

StyleDictionary.registerFormat({
  name: "catalyst/echarts",
  format: ({ dictionary }) => json(echartsTheme(tokenMap(dictionary))),
});

StyleDictionary.registerFormat({
  name: "catalyst/codemirror",
  format: ({ dictionary }) => json(codemirrorPalette(tokenMap(dictionary))),
});

function platform(dir, destination, format, theme) {
  return {
    buildPath: `${join(pkgRoot, "dist", dir)}/`,
    files: [{ destination, format, options: { theme } }],
  };
}

for (const theme of THEMES) {
  const sd = new StyleDictionary({
    usesDtcg: true,
    log: { verbosity: "silent" },
    source: [
      join(pkgRoot, "tokens", "base.json"),
      join(pkgRoot, "tokens", "themes", `${theme}.json`),
    ],
    platforms: {
      // JupyterLab is built first — it is the default editor per the v1 decisions.
      jupyterlab: platform("jupyterlab", `catalyst-${theme}.css`, "catalyst/jupyterlab", theme),
      tokens: platform("tokens", `catalyst-${theme}.json`, "catalyst/resolved-tokens", theme),
      vscode: platform("vscode", `catalyst-${theme}-color-theme.json`, "catalyst/vscode", theme),
      xterm: platform("xterm", `catalyst-${theme}.json`, "catalyst/xterm", theme),
      echarts: platform("echarts", `catalyst-${theme}.json`, "catalyst/echarts", theme),
      codemirror: platform("codemirror", `catalyst-${theme}.json`, "catalyst/codemirror", theme),
    },
  });
  await sd.buildAllPlatforms();
}

// ── Web bundle: Tailwind v4 preset + all three theme variable blocks ──
const variablesCss = webVariablesFile(
  ["light", "dark", "tokyo-night"].map((theme) =>
    webVariablesBlock(WEB_SELECTORS[theme], capturedTokens.get(theme))
  )
);
const tailwindCss = tailwindTheme(capturedTokens.get("dark"));
const indexCss = webIndexFile(tailwindCss, variablesCss);

const webDir = join(pkgRoot, "dist", "web");
await mkdir(webDir, { recursive: true });
await writeFile(join(webDir, "variables.css"), variablesCss);
await writeFile(join(webDir, "tailwind.css"), tailwindCss);
await writeFile(join(webDir, "index.css"), indexCss);

// ── xterm index module ──
await writeFile(
  join(pkgRoot, "dist", "xterm", "index.js"),
  xtermIndex({
    light: xtermTheme(capturedTokens.get("light")),
    dark: xtermTheme(capturedTokens.get("dark")),
    tokyoNight: xtermTheme(capturedTokens.get("tokyo-night")),
  })
);

// ── Sync web bundle into the UI app (interim until monorepo workspaces) ──
const uiStylesDir = join(pkgRoot, "..", "..", "ui", "src", "styles");
await mkdir(uiStylesDir, { recursive: true });
await writeFile(join(uiStylesDir, "catalyst-tokens.css"), indexCss);

process.stdout.write("catalyst tokens built: dist/{jupyterlab,tokens,vscode,xterm,echarts,codemirror,web} + ui sync\n");
