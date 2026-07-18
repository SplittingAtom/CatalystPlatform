import { ansiPalette, get } from "../lib.js";

/** xterm.js ITheme object for a theme. */
export function xtermTheme(tokens) {
  return {
    background: get(tokens, "terminal.background"),
    foreground: get(tokens, "terminal.foreground"),
    cursor: get(tokens, "terminal.cursor"),
    cursorAccent: get(tokens, "terminal.cursor-accent"),
    selectionBackground: get(tokens, "terminal.selection"),
    ...ansiPalette(tokens),
  };
}

/** ESM index re-exporting all built themes with a lookup helper. */
export function xtermIndex(themes) {
  const entries = Object.entries(themes)
    .map(([name, theme]) => `export const ${name} = ${JSON.stringify(theme, null, 2)};`)
    .join("\n\n");
  return `${entries}

const themes = { light, dark, "tokyo-night": tokyoNight };

export function getTerminalTheme(name) {
  return themes[name] ?? dark;
}
`;
}
