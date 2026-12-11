import { describe, expect, test } from "vitest";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";

const here = path.dirname(fileURLToPath(import.meta.url));
const repo = path.resolve(here, "../../..");
const read = (rel: string) => readFileSync(path.join(repo, rel), "utf8");

const BASE_CSS = "packages/ui/styles/base.css";
const CONSUMERS = ["ui/src/app/globals.css", "apps/workspaces/src/app/globals.css"];

describe("shared base stylesheet (CAT-315)", () => {
  const css = read(BASE_CSS);

  test("borders and focus rings default to the theme tokens", () => {
    expect(css).toMatch(/\*\s*\{\s*@apply border-border outline-ring\/50;/);
  });

  test("declares both theme variants", () => {
    expect(css).toContain("@custom-variant dark (&:is(.dark *));");
    expect(css).toContain("@custom-variant tokyo-night (&:is(.tokyo-night *));");
  });

  test("carries body typography, ambient background and themed scrollbars", () => {
    expect(css).toContain("letter-spacing: 0.01em;");
    expect(css).toMatch(/\.dark body,\s*\.tokyo-night body\s*\{\s*background-image:/);
    expect(css).toContain("::-webkit-scrollbar-thumb");
  });

  test(".glow-hover uses the Catalyst Card hover, not the louder full-primary glow", () => {
    const rule = css.slice(css.indexOf(".glow-hover:hover"));
    expect(rule).toContain("color-mix(in oklab, var(--primary) 20%, transparent)");
    expect(rule).toContain("0 0 20px var(--glow-color)");
    expect(rule).not.toContain("--glow-md");
  });

  test.each(CONSUMERS)("%s imports the shared base after the tokens", (file) => {
    const src = read(file);
    const tokens = src.search(/@import "[^"]*(catalyst-tokens|tokens\/dist\/web\/index)\.css";/);
    const base = src.indexOf('packages/ui/styles/base.css";');
    expect(tokens).toBeGreaterThan(-1);
    expect(base).toBeGreaterThan(tokens);
  });

  test.each(CONSUMERS)("%s no longer duplicates the shared base rules", (file) => {
    const src = read(file);
    expect(src).not.toContain("@custom-variant");
    expect(src).not.toContain(".dark ::-webkit-scrollbar-thumb");
    expect(src).not.toMatch(/\.glow-hover\s*\{/);
  });
});
