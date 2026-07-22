// UI Core Web Vitals collector for Catalyst Foundry (authenticated).
// Sets the `catalyst_token` cookie in the browser cookie store (the app reads it
// via document.cookie), navigates each key page on desktop + mobile, cold +
// warm, and collects real LCP/CLS/FCP/TBT/TTFB via PerformanceObserver plus a
// best-effort INP from a scripted interaction. Numbers are copied verbatim.
//
//   node scripts/bench/ui-cwv.mjs <cycle> <token-file>
// Env: FOUNDRY_HOST (default live). Browsers resolved from root node_modules.
import { chromium } from "playwright";
import fs from "node:fs";
import path from "node:path";

const CYCLE = process.argv[2] ?? "0";
const TOKEN_FILE = process.argv[3] ?? `${process.env.TMPDIR || "/tmp"}/.catalyst_bench_jwt`;
const HOST = process.env.FOUNDRY_HOST || "https://foundry.atom.splittingatom.io";
const TOKEN = fs.readFileSync(TOKEN_FILE, "utf8").trim();
const OUTDIR = path.resolve(`docs/perf/results/cycle-${CYCLE}/ui`);
fs.mkdirSync(OUTDIR, { recursive: true });

const PAGES = [
  { key: "P1_landing", url: "/" },
  { key: "P2_projects", url: "/workspaces/showcase" },
  { key: "P3_project", url: "/projects/showcase/lake-analytics" },
  { key: "P4_runtimes", url: "/runtimes" },
];
const PROFILES = [
  { name: "desktop", viewport: { width: 1366, height: 768 }, cpu: 1, isMobile: false },
  { name: "mobile", viewport: { width: 390, height: 844 }, cpu: 4, isMobile: true },
];

// Injected before any page script: wire up the observers Web Vitals need.
const VITALS_INIT = `
window.__vitals = { lcp: 0, cls: 0, longtasks: 0, fcp: 0 };
try {
  new PerformanceObserver((l) => {
    for (const e of l.getEntries()) window.__vitals.lcp = e.renderTime || e.loadTime || e.startTime;
  }).observe({ type: 'largest-contentful-paint', buffered: true });
} catch (e) {}
try {
  new PerformanceObserver((l) => {
    for (const e of l.getEntries()) if (!e.hadRecentInput) window.__vitals.cls += e.value;
  }).observe({ type: 'layout-shift', buffered: true });
} catch (e) {}
try {
  new PerformanceObserver((l) => {
    for (const e of l.getEntries()) window.__vitals.longtasks += Math.max(0, e.duration - 50);
  }).observe({ type: 'longtask', buffered: true });
} catch (e) {}
`;

const readVitals = async (page) =>
  page.evaluate(() => {
    const nav = performance.getEntriesByType("navigation")[0] || {};
    const fcpEntry = performance.getEntriesByName("first-contentful-paint")[0];
    return {
      ttfb: Math.round(nav.responseStart || 0),
      fcp: Math.round(fcpEntry ? fcpEntry.startTime : 0),
      lcp: Math.round(window.__vitals.lcp || 0),
      cls: +(window.__vitals.cls || 0).toFixed(4),
      tbt: Math.round(window.__vitals.longtasks || 0), // TBT ≈ Σ(longtask-50ms) after FCP
      dcl: Math.round(nav.domContentLoadedEventEnd || 0),
      load: Math.round(nav.loadEventEnd || 0),
    };
  });

// Best-effort INP: click the first interactive element, measure event→processing.
const measureINP = async (page) => {
  try {
    await page.evaluate(() => {
      window.__inp = 0;
      new PerformanceObserver((l) => {
        for (const e of l.getEntries())
          if (e.interactionId) window.__inp = Math.max(window.__inp, e.duration);
      }).observe({ type: "event", buffered: true, durationThreshold: 0 });
    });
    const target = page.locator("button, a[href], [role=button]").first();
    if ((await target.count()) > 0) {
      await target.click({ trial: false, timeout: 2000 }).catch(() => {});
      await page.waitForTimeout(400);
    }
    return page.evaluate(() => Math.round(window.__inp || 0));
  } catch {
    return null;
  }
};

const navigate = async (page, url) => {
  // NOTE: the app polls every 5s + holds SSE streams open, so `networkidle`
  // never fires. Use `load` + a fixed settle window for LCP/CLS to stabilize.
  const t0 = Date.now();
  const resp = await page.goto(url, { waitUntil: "load", timeout: 30000 }).catch(() => null);
  await page.waitForTimeout(3500); // let LCP/CLS/long-tasks settle
  return { status: resp ? resp.status() : 0, wall_ms: Date.now() - t0 };
};

const run = async () => {
  const browser = await chromium.launch({ headless: true });
  const results = [];
  for (const profile of PROFILES) {
    for (const p of PAGES) {
      const context = await browser.newContext({
        viewport: profile.viewport,
        isMobile: profile.isMobile,
        deviceScaleFactor: profile.isMobile ? 3 : 1,
        ignoreHTTPSErrors: true,
      });
      await context.addCookies([
        { name: "catalyst_token", value: TOKEN, domain: ".atom.splittingatom.io", path: "/" },
      ]);
      await context.addInitScript(VITALS_INIT);
      const page = await context.newPage();
      if (profile.cpu > 1) {
        const cdp = await context.newCDPSession(page);
        await cdp.send("Emulation.setCPUThrottlingRate", { rate: profile.cpu });
      }
      const full = HOST + p.url;
      // COLD
      const cold = await navigate(page, full);
      const coldV = await readVitals(page);
      const inp = await measureINP(page);
      // WARM (reload same context)
      const warm = await navigate(page, full);
      const warmV = await readVitals(page);

      results.push({
        page: p.key, url: p.url, profile: profile.name,
        cold: { ...coldV, http: cold.status, wall_ms: cold.wall_ms, inp_ms: inp },
        warm: { ...warmV, http: warm.status, wall_ms: warm.wall_ms },
      });
      process.stdout.write(
        `${profile.name.padEnd(7)} ${p.key.padEnd(13)} http=${cold.status} ` +
        `LCP=${coldV.lcp} FCP=${coldV.fcp} CLS=${coldV.cls} TBT=${coldV.tbt} INP=${inp ?? "-"} (cold)\n`
      );
      await context.close();
    }
  }
  await browser.close();
  fs.writeFileSync(path.join(OUTDIR, "cwv.json"), JSON.stringify(results, null, 2));
  console.log(`\nCWV results -> ${path.join(OUTDIR, "cwv.json")}`);
};

run().catch((e) => { console.error(e); process.exit(1); });
