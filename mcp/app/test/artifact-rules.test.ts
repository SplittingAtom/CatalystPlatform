import { describe, expect, it } from "vitest";
// @ts-expect-error plain .mjs module without types
import { MAX_BYTES, artifactProblems, sourceProblems } from "../scripts/artifact-rules.mjs";

const ok = "<!doctype html><html><script type=module>let x=1</script></html>";
const problemsOf = (body: string): string[] => artifactProblems(ok.replace("let x=1", body), 100);

describe("artifact rules", () => {
  it("passes a clean page and the tolerated constants", () => {
    expect(artifactProblems(ok, 100)).toEqual([]);
    expect(problemsOf('const s="http://www.w3.org/2000/svg";try{return Function(``),!0}catch{return!1}')).toEqual([]);
  });

  it("enforces size and doctype", () => {
    expect(MAX_BYTES).toBe(3 * 1024 * 1024);
    expect(artifactProblems(ok, MAX_BYTES)).toEqual([]);
    expect(artifactProblems(ok, MAX_BYTES + 1)).toHaveLength(1);
    expect(artifactProblems("<html></html>", 10)).toHaveLength(1);
  });

  it.each([
    "fetch(u)", "const f=fetch", "globalThis.fetch", "new WebSocket(u)", "new EventSource(u)", "navigator.sendBeacon(u)",
    "new Worker(u)", "URL.createObjectURL(b)", "import(u)", "eval(s)", "new Function(s)", "Function(s)", "document.write(s)",
    "window.open(u)", "location.href=u", "location.assign(u)", "location.replace(u)", "document.createElement(t)",
    "i.src=u", "new Image()", '"<img src=x>"', '"<form>"', '"<meta http-equiv=refresh>"', '"<iframe>"', "@import url(x)",
  ])("refuses %s", (body) => {
    expect(problemsOf(body).length).toBeGreaterThan(0);
  });

  it.each(["https://evil.example/x", "http://evil.example", "wss://evil.example/s", "ws://evil.example", "ftp://evil.example"])(
    "refuses the URL %s",
    (url) => {
      expect(problemsOf(`const u="${url}"`).some((p) => p.includes("allowlist"))).toBe(true);
    },
  );

  it("refuses protocol-relative URLs and src attributes", () => {
    expect(problemsOf('const u="//evil.example/x"').some((p) => p.includes("protocol-relative"))).toBe(true);
    expect(artifactProblems('<!doctype html><script src="data:text/javascript,1"></script>', 50).length).toBeGreaterThan(0);
  });

  it("refuses raw HTML injection and host side effects in our source", () => {
    expect(sourceProblems("x.tsx", "<div dangerouslySetInnerHTML={x} />")).toHaveLength(1);
    expect(sourceProblems("x.ts", "app.openLink(u); app.downloadFile(f)")).toHaveLength(2);
    expect(sourceProblems("src/bridge.ts", "app.openLink(u)")).toHaveLength(1);
    expect(sourceProblems("src/foundry/bridge.ts", "app.openLink(u)")).toEqual([]);
    expect(sourceProblems("src/foundry/WorkspacePicker.tsx", "bridge.openLink(u)")).toEqual([]);
    expect(sourceProblems("src/explorer/Explorer.tsx", "bridge.openLink(u)")).toHaveLength(1);
    expect(sourceProblems("x.ts", "render(<p>{name}</p>)")).toEqual([]);
  });

  describe("charts allowance (Lake Query bundles ECharts, CAT-296)", () => {
    const charts = { charts: true };
    const withCharts = (body: string): string[] => artifactProblems(ok.replace("let x=1", body), 100, charts);
    const loadImage = "loadImage:function(r,e,t){var i=new Image;return i.onload=e,i.onerror=t,i.src=r,i}";

    it("tolerates ECharts' canvas/div creation, its loadImage helper and the zrender licence link", () => {
      expect(withCharts('document.createElement("canvas");document.createElement("div")')).toEqual([]);
      expect(withCharts("document.createElement(`canvas`);document.createElement('div')")).toEqual([]); // the minifier's quoting
      expect(withCharts("document.createElement(`script`)").length).toBeGreaterThan(0);
      expect(withCharts("document.createElement(`canvas')").length).toBeGreaterThan(0); // mismatched quotes are not the pattern
      expect(withCharts(loadImage)).toEqual([]);
      expect(withCharts('const l="https://github.com/ecomfe/zrender/blob/master/LICENSE"')).toEqual([]);
    });

    it("still refuses every other element, image load and URL", () => {
      expect(withCharts('document.createElement("script")').length).toBeGreaterThan(0);
      expect(withCharts('document.createElement("canvas");document.createElement("iframe")').length).toBeGreaterThan(0);
      expect(withCharts("var i=new Image;i.src=u").length).toBeGreaterThan(0);
      expect(withCharts(loadImage + ";var j=new Image").length).toBeGreaterThan(0);
      expect(withCharts('const u="https://evil.example/x"').length).toBeGreaterThan(0);
    });

    it("is off unless asked for: other apps keep the strict rules", () => {
      expect(problemsOf('document.createElement("canvas")').length).toBeGreaterThan(0);
      expect(problemsOf(loadImage).length).toBeGreaterThan(0);
      expect(problemsOf('const l="https://github.com/ecomfe/zrender/blob/master/LICENSE"').length).toBeGreaterThan(0);
    });
  });
});
