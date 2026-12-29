// The rules check-artifact.mjs enforces on the built Lakehouse Explorer
// (spec M19), as pure functions so the negative cases are unit-tested
// (test/artifact-rules.test.ts).

// Raised from 300 KB to 3 MB (owner decision 2026-12-04, CAT-296) so Lake
// Query can bundle ECharts for parity with the Catalyst Query tool's charts.
export const MAX_BYTES = 3 * 1024 * 1024;

// Constructs that fetch, connect, spawn or evaluate code. The host's CSP is
// the real boundary; this keeps the app from even trying.
const FORBIDDEN = [
  // network and workers, called or stored as a reference
  "fetch(", "=fetch", ".fetch", "XMLHttpRequest", "WebSocket(", "EventSource", "sendBeacon", "new Worker",
  "SharedWorker", "importScripts", "createObjectURL",
  // code evaluation and navigation
  "import(", "eval(", "new Function", "document.write", "window.open", "location.href", "location.assign",
  "location.replace", "createElement(", ".src=", "srcset", "new Image",
  // markup that loads or submits
  "<script src", "<link", "<iframe", "<img", "<object", "<embed", "<form", "http-equiv", "@import",
  "url(http", "url(//", "srcdoc",
];

// zod probes whether eval is allowed (and never uses it under a CSP that
// forbids it); this exact snippet is the only Function( tolerated.
const FUNCTION_PROBE = "try{return Function(``),!0}catch{return!1}";

// URLs that appear in bundled dependencies as identifiers or namespaces, never
// as something loaded: JSON Schema $schema ids (zod), DOM namespaces (Preact),
// a zod IPv6 validation template, an example in ext-apps' CSP docs, and the
// cfworker validator's repository link.
const ALLOWED_URLS = new Set([
  "http://json-schema.org/draft-04/schema#",
  "http://json-schema.org/draft-07/schema#",
  "http://json-schema.org/draft/2019-09/schema",
  "https://json-schema.org/draft/2019-09/schema",
  "https://json-schema.org/draft/2020-12/schema",
  "http://www.w3.org/1998/Math/MathML",
  "http://www.w3.org/1999/xhtml",
  "http://www.w3.org/2000/svg",
  "http://[${e}]",
  "https://*.example.com",
  "https://github.com/cfworker",
]);

// Charts allowance (CAT-296): ECharts creates its own <canvas> and <div>
// (container, tooltip) and carries a loadImage helper that only runs for
// image symbols, which Lake Query never configures (and the host CSP blocks).
// Only an artifact built with { charts: true } (lake-query.html) gets these,
// and only in these exact shapes: createElement of anything else, any other
// new Image or .src=, and any other URL stay refused.
const CHART_ELEMENTS = /createElement\(([`"'])(?:canvas|div)\1\)/g;
// The loadImage shape is ECharts 6.1.0's (pinned exactly in package.json);
// re-check this allowance whenever echarts is upgraded.
const CHART_LOAD_IMAGE = /var (\w+)=new Image;return \1\.onload=\w+,\1\.onerror=\w+,\1\.src=\w+,\1/g;
const CHART_URLS = new Set(["https://github.com/ecomfe/zrender/blob/master/LICENSE"]);

// Our own source must not reach for raw HTML injection either.
const FORBIDDEN_IN_SOURCE = ["dangerouslySetInnerHTML", "innerHTML", "openLink", "downloadFile"];
// openLink (ui/open-link, the host opens a tab) is allowed ONLY under
// src/foundry/ (the Workspace Picker and its own bridge; owner ask
// 2026-11-07: clicking an application opens it). The shared bridge and the
// lake apps stay link-free (spec M11) and their bundles unchanged.
const OPEN_LINK_ALLOWED = /[\/]foundry[\/]/;

/** Problems with the built artifact; empty when it passes. */
export function artifactProblems(html, byteLength, { charts = false } = {}) {
  const problems = [];
  const urls = charts ? new Set([...ALLOWED_URLS, ...CHART_URLS]) : ALLOWED_URLS;
  if (charts) html = html.replace(CHART_ELEMENTS, "").replace(CHART_LOAD_IMAGE, "");
  if (byteLength > MAX_BYTES) problems.push(`artifact is ${byteLength} bytes; the budget is ${MAX_BYTES}`);
  if (!html.toLowerCase().startsWith("<!doctype html>")) problems.push("artifact does not start with <!doctype html>");
  for (const f of FORBIDDEN) if (html.includes(f)) problems.push(`artifact contains forbidden construct ${JSON.stringify(f)}`);
  if (html.split("Function(").length - 1 !== html.split(FUNCTION_PROBE).length - 1) {
    problems.push("artifact contains Function( beyond zod's eval probe");
  }
  // Absolute URLs of any network scheme must be allowlisted constants.
  for (const m of html.matchAll(/\b(?:https?|wss?|ftp):\/\/[^\s"'`()<>\\]*/gi)) {
    if (!urls.has(m[0])) problems.push(`artifact contains a URL outside the allowlist: ${m[0]}`);
  }
  // Protocol-relative URLs in string literals (//host.tld...) are never allowed.
  for (const m of html.matchAll(/["'`=]\/\/[A-Za-z0-9-]+\.[A-Za-z][^\s"'`()<>\\]*/g)) {
    problems.push(`artifact contains a protocol-relative URL: ${m[0].slice(1)}`);
  }
  if (/\ssrc\s*=/i.test(html.replace(/<svg[\s\S]*?<\/svg>/gi, ""))) problems.push("artifact has a src= attribute");
  return problems;
}

/** Problems with one of the app's own source files. */
export function sourceProblems(name, text) {
  return FORBIDDEN_IN_SOURCE.filter((f) => text.includes(f))
    .filter((f) => !(f === "openLink" && OPEN_LINK_ALLOWED.test(name)))
    .map((f) => `${name} uses ${f}`);
}
