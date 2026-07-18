import { BANNER, colorNames, get } from "../lib.js";

const RADIUS_STEPS = [
  ["sm", "calc(var(--radius) - 2px)"],
  ["md", "var(--radius)"],
  ["lg", "calc(var(--radius) + 2px)"],
  ["xl", "calc(var(--radius) + 4px)"],
  ["2xl", "calc(var(--radius) + 8px)"],
  ["3xl", "calc(var(--radius) + 12px)"],
  ["4xl", "calc(var(--radius) + 16px)"],
];

// The layered glow system ("Rehoboam glow") is structural: every level is a
// stack of drop-shadows in the theme's --glow-color.
const GLOW_LEVELS = [
  ["xs", "0 0 4px var(--glow-color)"],
  ["sm", "0 0 8px var(--glow-color), 0 0 4px var(--glow-color)"],
  ["md", "0 0 16px var(--glow-color), 0 0 8px var(--glow-color)"],
  ["lg", "0 0 32px var(--glow-color), 0 0 16px var(--glow-color), 0 0 4px var(--glow-color)"],
  ["xl", "0 0 48px var(--glow-color), 0 0 24px var(--glow-color), 0 0 8px var(--glow-color)"],
];

const STATUS_NAMES = ["success", "warning", "error", "info"];

/**
 * One CSS custom-property block for a theme.
 * `:root` (light) additionally carries the shared --radius base so the
 * output matches the legacy globals.css structure exactly.
 */
export function webVariablesBlock(selector, tokens) {
  const lines = [`${selector} {`];
  if (selector === ":root") {
    lines.push(`  --radius: ${get(tokens, "radius.base")};`);
  }
  lines.push(`  --glow-color: ${get(tokens, "color.glow-color")};`);
  for (const name of colorNames(tokens)) {
    if (name === "glow-color") continue;
    lines.push(`  --${name}: ${get(tokens, `color.${name}`)};`);
  }
  for (const name of STATUS_NAMES) {
    lines.push(`  --status-${name}: ${get(tokens, `status.${name}`)};`);
  }
  lines.push("}");
  return lines.join("\n");
}

/**
 * Tailwind v4 CSS-first "preset": the @theme block mapping semantic
 * variables onto Tailwind utility namespaces. Import this (or index.css)
 * from a stylesheet processed by @tailwindcss/postcss.
 */
export function tailwindTheme(tokens) {
  const lines = ["@theme inline {"];
  for (const name of colorNames(tokens)) {
    if (name === "glow-color") continue;
    lines.push(`  --color-${name}: var(--${name});`);
  }
  for (const name of STATUS_NAMES) {
    lines.push(`  --color-status-${name}: var(--status-${name});`);
  }
  // Font variables are injected by next/font in the app layout; the token
  // stacks are the non-Next fallback.
  lines.push("  --font-sans: var(--font-outfit);");
  lines.push("  --font-mono: var(--font-jetbrains-mono);");
  for (const [step, value] of RADIUS_STEPS) {
    lines.push(`  --radius-${step}: ${value};`);
  }
  for (const [level, value] of GLOW_LEVELS) {
    lines.push(`  --glow-${level}: ${value};`);
  }
  lines.push("}");
  return `/* ${BANNER} */\n${lines.join("\n")}\n`;
}

export function webVariablesFile(blocks) {
  return `/* ${BANNER} */\n${blocks.join("\n\n")}\n`;
}

export function webIndexFile(tailwindCss, variablesCss) {
  const strip = (css) => css.replace(/^\/\* GENERATED[^\n]*\*\/\n/, "");
  return `/* ${BANNER}
 *
 * Catalyst design tokens — web bundle.
 *  - @theme block: Tailwind v4 preset (requires @tailwindcss/postcss)
 *  - :root / .dark / .tokyo-night: theme variables (light, dark, tokyo-night)
 */
${strip(tailwindCss)}
${strip(variablesCss)}`;
}
