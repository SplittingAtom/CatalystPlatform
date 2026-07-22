// UI steady-state request-rate measurement (Cycle 3 metric).
// Counts /bff requests over a fixed window on key pages, once with the tab
// FOREGROUND and once with it HIDDEN (document.hidden overridden + a
// visibilitychange dispatched). Background-tab polling should drop to ~0 after
// the usePolling change; before, setInterval keeps firing regardless.
//
//   node scripts/bench/ui-steady.mjs <cycle> <token-file>
import { chromium } from "playwright";
import fs from "node:fs";
import path from "node:path";

const CYCLE = process.argv[2] ?? "0";
const TOKEN_FILE = process.argv[3] ?? `${process.env.TMPDIR || "/tmp"}/.catalyst_bench_jwt`;
const HOST = process.env.FOUNDRY_HOST || "https://foundry.atom.splittingatom.io";
const TOKEN = fs.readFileSync(TOKEN_FILE, "utf8").trim();
const OUTDIR = path.resolve(`docs/perf/results/cycle-${CYCLE}/ui`);
fs.mkdirSync(OUTDIR, { recursive: true });

const WINDOW_MS = 30000;
const PAGES = [
  { key: "P1_landing", url: "/" },
  { key: "P4_runtimes", url: "/runtimes" },
];

const HIDE = `
Object.defineProperty(document, 'hidden', { configurable: true, get: () => true });
Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' });
document.dispatchEvent(new Event('visibilitychange'));
`;

const run = async () => {
  const browser = await chromium.launch({ headless: true });
  const results = [];
  for (const p of PAGES) {
    const context = await browser.newContext({ viewport: { width: 1366, height: 768 }, ignoreHTTPSErrors: true });
    await context.addCookies([{ name: "catalyst_token", value: TOKEN, domain: ".atom.splittingatom.io", path: "/" }]);
    const page = await context.newPage();
    let bff = 0;
    page.on("request", (r) => { if (r.url().includes("/bff/")) bff++; });

    await page.goto(HOST + p.url, { waitUntil: "load", timeout: 30000 }).catch(() => {});
    await page.waitForTimeout(3000); // settle initial load

    // Foreground window
    bff = 0;
    await page.waitForTimeout(WINDOW_MS);
    const fg = bff;

    // Hidden window
    await page.evaluate(HIDE);
    await page.waitForTimeout(500);
    bff = 0;
    await page.waitForTimeout(WINDOW_MS);
    const hidden = bff;

    results.push({ page: p.key, window_s: WINDOW_MS / 1000, bff_foreground: fg, bff_hidden: hidden });
    process.stdout.write(`${p.key.padEnd(13)} /bff reqs — foreground=${fg}/30s  hidden=${hidden}/30s\n`);
    await context.close();
  }
  await browser.close();
  fs.writeFileSync(path.join(OUTDIR, "steady.json"), JSON.stringify(results, null, 2));
  console.log(`\nsteady-state results -> ${path.join(OUTDIR, "steady.json")}`);
};

run().catch((e) => { console.error(e); process.exit(1); });
