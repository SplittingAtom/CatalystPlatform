import { describe, expect, test } from "vitest";
import { readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";

/**
 * Foundry panels must use the shared Catalyst surfaces from @catalyst/ui
 * (Card family / Tile for tiles, panels and panes; Modal for
 * modals) so they look identical to the Data Lake.
 * CAT-317 (migration) / CAT-318 (guard).
 */

const SRC = path.resolve(__dirname, "../..");

/**
 * Deliberate non-panel uses of the panel recipe. Each entry: a file (relative
 * to src/) plus a substring of the offending class string, and why it stays.
 */
const ALLOWED: ReadonlyArray<{ file: string; snippet: string; reason: string }> = [
  { file: "components/agents/thread.tsx", snippet: "max-w-[92%] rounded-lg border bg-card", reason: "assistant chat message bubble, not a panel" },
  { file: "components/agents/thread.tsx", snippet: "flex items-end gap-2 rounded-lg border bg-card p-2", reason: "chat composer input bar, not a panel" },
];

interface Hit {
  file: string;
  line: number;
  text: string;
}

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = path.join(dir, name);
    if (name === "__tests__" || name === "node_modules") return [];
    if (statSync(full).isDirectory()) return sourceFiles(full);
    return /\.tsx?$/.test(name) ? [full] : [];
  });
}

/** Every string literal / template literal that looks like a class list. */
function classStrings(src: string): Array<{ index: number; value: string }> {
  const out: Array<{ index: number; value: string }> = [];
  const re = /"([^"\n]*)"|`([^`]*)`/g;
  for (let m = re.exec(src); m; m = re.exec(src)) {
    out.push({ index: m.index, value: m[1] ?? m[2] ?? "" });
  }
  return out;
}

const tokens = (cls: string) => new Set(cls.split(/\s+/).filter(Boolean));

function isHandRolledPanel(cls: string): boolean {
  const t = tokens(cls);
  return t.has("rounded-lg") && t.has("bg-card") && t.has("border");
}

function scan(predicate: (cls: string) => boolean): Hit[] {
  return sourceFiles(SRC).flatMap((abs) => {
    const file = path.relative(SRC, abs);
    const src = readFileSync(abs, "utf8");
    return classStrings(src)
      .filter(({ value }) => predicate(value))
      .filter(({ value }) => !ALLOWED.some((a) => a.file === file && value.includes(a.snippet)))
      .map(({ index, value }) => ({
        file,
        line: src.slice(0, index).split("\n").length,
        text: value.trim().slice(0, 100),
      }));
  });
}

const report = (hits: Hit[]) => hits.map((h) => `${h.file}:${h.line}  ${h.text}`).join("\n");

describe("Foundry uses the shared Catalyst surfaces", () => {
  test("no hand-rolled `rounded-lg border bg-card` panels (use Card / Tile / Modal)", () => {
    const hits = scan(isHandRolledPanel);
    expect(hits, `\n${report(hits)}\n`).toEqual([]);
  });

  test("no `.glow-hover` (Card carries the Catalyst hover)", () => {
    const hits = scan((cls) => tokens(cls).has("glow-hover"));
    expect(hits, `\n${report(hits)}\n`).toEqual([]);
  });

  test("no hand-rolled modal overlays (use Modal)", () => {
    const hits = scan((cls) => tokens(cls).has("bg-black/50"));
    expect(hits, `\n${report(hits)}\n`).toEqual([]);
  });

  test("every allowlist entry still matches something (no stale exceptions)", () => {
    const stale = ALLOWED.filter(({ file, snippet }) => {
      const abs = path.join(SRC, file);
      try {
        return !readFileSync(abs, "utf8").includes(snippet);
      } catch {
        return true;
      }
    });
    expect(stale).toEqual([]);
  });
});

describe("Foundry uses the shared dialogs (CAT-380)", () => {
  test("no modal built from the overlay class strings (use Modal, CAT-402)", () => {
    const hits = sourceFiles(SRC)
      .filter((abs) => /DIALOG_(?:OVERLAY|SURFACE)|["` ]fixed inset-0/.test(readFileSync(abs, "utf8")))
      .map((abs) => path.relative(SRC, abs));
    expect(hits).toEqual([]);
  });

  test("every Modal has a DialogTitle, which names it for screen readers", () => {
    const missing = sourceFiles(SRC).filter((abs) => {
      const src = readFileSync(abs, "utf8");
      const count = (re: RegExp) => src.match(re)?.length ?? 0;
      return count(/<Modal[\s>]/g) !== count(/<DialogTitle[\s>]/g);
    });
    expect(missing.map((abs) => path.relative(SRC, abs))).toEqual([]);
  });

  test("no window.confirm / prompt / alert (use useConfirm / usePrompt / useToast)", () => {
    const hits = sourceFiles(SRC).flatMap((abs) =>
      [...readFileSync(abs, "utf8").matchAll(/\b(?:window|globalThis)\.(?:confirm|prompt|alert)\s*\(/g)]
        .map((m) => `${path.relative(SRC, abs)}: ${m[0]}`));
    expect(hits).toEqual([]);
  });
});
