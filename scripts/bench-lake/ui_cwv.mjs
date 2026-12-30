#!/usr/bin/env node
// Catalyst lake-perf — Workstream B UI Core Web Vitals collector (Cycle 0 baseline).
//
// Logs in through the real /login form (Supabase browser client), then measures
// lab CWV on each key route: LCP, CLS, FCP, TTFB, TBT (sum of long-task blocking
// time), DOMContentLoaded, load, and transferred JS bytes. Cold (first visit in a
// fresh context) + warm (reload, HTTP cache primed). INP is an interaction/field
// metric with no stable lab value — TBT is reported as its lab proxy, same as
// Lighthouse. Also times "first row" for a real query on the home dashboard.
//
// Part of the FROZEN CONTRACT (Cycle 0). Reproducible: `node scripts/bench-lake/ui_cwv.mjs`.
//
// Env: UI (default https://catalyst.atom.splittingatom.io), BENCH_EMAIL, BENCH_PASSWORD,
//      CWV_OUT (default docs/perf-lake/results/cycle-0/ui-cwv), CWV_SETTLE_MS (default 4500).
//
// Immutable style: accumulates into new arrays; never mutates page-returned objects.

import { chromium } from 'playwright';
import { writeFileSync, mkdirSync } from 'node:fs';
import { dirname } from 'node:path';

const UI = process.env.UI || 'https://catalyst.atom.splittingatom.io';
const EMAIL = process.env.BENCH_EMAIL || 'claude@splittingatom.com';
const PASSWORD = process.env.BENCH_PASSWORD || process.env.CATALYST_TEST_PASSWORD;
if (!PASSWORD) throw new Error('set BENCH_PASSWORD or CATALYST_TEST_PASSWORD');
const OUT = process.env.CWV_OUT || 'docs/perf-lake/results/cycle-0/ui-cwv';
const SETTLE_MS = parseInt(process.env.CWV_SETTLE_MS || '4500', 10);

// Hard-navigable routes covering Workstream B page classes. Redirect-only routes
// (/configurations, /infrastructure → /admin) are excluded.
const ROUTES = [
  { name: 'login', path: '/login', auth: false },
  { name: 'home_dashboard', path: '/', auth: true },
  { name: 'admin_config', path: '/admin', auth: true },
  { name: 'user_management', path: '/user-management', auth: true },
  { name: 'compute', path: '/compute', auth: true },
  { name: 'gists', path: '/gists', auth: true },
  { name: 'settings', path: '/settings', auth: true },
];

// Injected before every navigation: wire up PerformanceObservers that stash the
// running CWV state on window.__cwv so we can read it after the page settles.
const CWV_INIT = () => {
  window.__cwv = { lcp: 0, cls: 0, fcp: 0, longtasks: 0 };
  try {
    new PerformanceObserver((list) => {
      for (const e of list.getEntries()) window.__cwv.lcp = e.startTime;
    }).observe({ type: 'largest-contentful-paint', buffered: true });
  } catch (_) {}
  try {
    new PerformanceObserver((list) => {
      for (const e of list.getEntries()) {
        if (!e.hadRecentInput) window.__cwv.cls += e.value;
      }
    }).observe({ type: 'layout-shift', buffered: true });
  } catch (_) {}
  try {
    new PerformanceObserver((list) => {
      for (const e of list.getEntries()) {
        if (e.name === 'first-contentful-paint') window.__cwv.fcp = e.startTime;
      }
    }).observe({ type: 'paint', buffered: true });
  } catch (_) {}
  try {
    // TBT proxy: blocking time = time each long task runs beyond 50ms.
    new PerformanceObserver((list) => {
      for (const e of list.getEntries()) window.__cwv.longtasks += Math.max(0, e.duration - 50);
    }).observe({ type: 'longtask', buffered: true });
  } catch (_) {}
};

// Read the settled CWV plus navigation-timing + JS transfer size from the page.
const CWV_READ = () => {
  const nav = performance.getEntriesByType('navigation')[0] || {};
  const js = performance
    .getEntriesByType('resource')
    .filter((r) => r.initiatorType === 'script' || /\.js(\?|$)/.test(r.name))
    .reduce((sum, r) => sum + (r.transferSize || 0), 0);
  const c = window.__cwv || {};
  return {
    lcp_ms: Math.round(c.lcp || 0),
    cls: Math.round((c.cls || 0) * 1000) / 1000,
    fcp_ms: Math.round(c.fcp || 0),
    tbt_ms: Math.round(c.longtasks || 0),
    ttfb_ms: Math.round(nav.responseStart || 0),
    dcl_ms: Math.round(nav.domContentLoadedEventEnd || 0),
    load_ms: Math.round(nav.loadEventEnd || 0),
    js_kb: Math.round(js / 1024),
  };
};

async function measure(context, path) {
  const page = await context.newPage();
  await page.addInitScript(CWV_INIT);
  await page.goto(`${UI}${path}`, { waitUntil: 'load', timeout: 45000 });
  await page.waitForTimeout(SETTLE_MS);
  const metrics = await page.evaluate(CWV_READ);
  await page.close();
  return metrics;
}

async function login(context) {
  const page = await context.newPage();
  await page.goto(`${UI}/login`, { waitUntil: 'domcontentloaded', timeout: 45000 });
  // The login form hydrates client-side (Next.js SPA) — wait for it to render.
  await page.waitForSelector('#email', { state: 'visible', timeout: 20000 });
  await page.fill('#email', EMAIL);
  await page.fill('#password', PASSWORD);
  await Promise.all([
    page.waitForURL((u) => !u.pathname.startsWith('/login'), { timeout: 45000 }).catch(() => {}),
    page.click('button[type="submit"]'),
  ]);
  await page.waitForTimeout(2500);
  const ok = !page.url().includes('/login');
  await page.close();
  return ok;
}

// Time-to-first-row: on the home dashboard, open the Query tab, type a SQL query,
// execute, and measure until a result cell renders. Best-effort (selectors may
// shift) — records a note instead of failing the whole run.
async function queryFirstRow(context) {
  const page = await context.newPage();
  try {
    await page.goto(`${UI}/`, { waitUntil: 'load', timeout: 45000 });
    await page.waitForTimeout(2000);
    const queryTab = page.getByRole('button', { name: /query/i }).first();
    if (await queryTab.isVisible().catch(() => false)) await queryTab.click();
    await page.waitForTimeout(1500);
    const editor = page.locator('.cm-content').first();
    if (!(await editor.isVisible().catch(() => false))) {
      return { note: 'query editor (.cm-content) not found — skipped' };
    }
    await editor.click();
    await page.keyboard.type('SELECT player_id, year_id, hr FROM mlb.lahman.batting WHERE year_id = 2001 LIMIT 50');
    const t0 = Date.now();
    const execBtn = page.getByRole('button', { name: /execute|run/i }).first();
    await execBtn.click();
    // Wait for a results grid cell / row to appear.
    await page.locator('table tbody tr, [role="row"], .results-grid').first().waitFor({ timeout: 30000 });
    return { time_to_first_row_ms: Date.now() - t0 };
  } catch (e) {
    return { note: `query interaction failed: ${String(e).slice(0, 140)}` };
  } finally {
    await page.close();
  }
}

async function main() {
  const stampStart = Date.now();
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  const results = [];
  let queryResult = { note: 'not run' };
  try {
    // One authed context so warm reads reuse the primed HTTP cache + session.
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const loggedIn = await login(context);
    if (!loggedIn) console.error('[ui_cwv] WARNING: login did not leave /login — authed routes may 302');

    for (const r of ROUTES) {
      process.stderr.write(`[ui_cwv] ${r.name.padEnd(18)} `);
      try {
        const cold = await measure(context, r.path);
        const warm = await measure(context, r.path);
        results.push({ route: r.name, path: r.path, cold, warm });
        process.stderr.write(`LCP cold=${cold.lcp_ms} warm=${warm.lcp_ms}ms  CLS=${cold.cls}  TBT=${cold.tbt_ms}ms  JS=${cold.js_kb}KB\n`);
      } catch (e) {
        results.push({ route: r.name, path: r.path, error: String(e).slice(0, 160) });
        process.stderr.write(`ERR ${String(e).slice(0, 80)}\n`);
      }
    }

    process.stderr.write('[ui_cwv] query time-to-first-row ...\n');
    queryResult = await queryFirstRow(context);
    process.stderr.write(`[ui_cwv] ${JSON.stringify(queryResult)}\n`);

    await context.close();
  } finally {
    await browser.close();
  }

  const payload = {
    ui: UI,
    settle_ms: SETTLE_MS,
    duration_s: Math.round((Date.now() - stampStart) / 1000),
    routes: results,
    query_first_row: queryResult,
  };
  mkdirSync(dirname(OUT), { recursive: true });
  writeFileSync(`${OUT}.json`, JSON.stringify(payload, null, 2));

  const lines = [
    '# UI Core Web Vitals (Cycle 0 baseline)',
    '',
    `UI: ${UI} · settle ${SETTLE_MS}ms · cold=first visit, warm=reload · TBT = INP lab proxy`,
    '',
    '| route | LCP cold/warm ms | FCP cold ms | CLS | TBT ms | TTFB ms | load cold ms | JS KB |',
    '|---|---|---|---|---|---|---|---|',
  ];
  for (const r of results) {
    if (r.error) {
      lines.push(`| ${r.route} | ERR | — | — | — | — | — | — |`);
      continue;
    }
    const c = r.cold, w = r.warm;
    lines.push(
      `| ${r.route} | ${c.lcp_ms}/${w.lcp_ms} | ${c.fcp_ms} | ${c.cls} | ${c.tbt_ms} | ${c.ttfb_ms} | ${c.load_ms} | ${c.js_kb} |`,
    );
  }
  lines.push('');
  lines.push(
    `Query time-to-first-row: ${JSON.stringify(queryResult)}`,
  );
  writeFileSync(`${OUT}.md`, lines.join('\n') + '\n');
  console.error(`[ui_cwv] wrote ${OUT}.json / .md (${payload.duration_s}s)`);
}

main().catch((e) => {
  console.error('[ui_cwv] FATAL', e);
  process.exit(1);
});
