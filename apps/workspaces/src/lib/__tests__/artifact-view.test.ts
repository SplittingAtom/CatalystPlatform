import { describe, expect, test } from "vitest";
import { ARTIFACT_CSP, buildSrcDoc, downloadName, highlight, SANDBOX } from "@/lib/artifact-view";

const CSP_TAG = `<meta http-equiv="Content-Security-Policy"`;

describe("buildSrcDoc", () => {
  test("the document ALWAYS starts with our head + CSP, before anything the artifact supplies", () => {
    const doc = buildSrcDoc("html", "<html><head><title>t</title></head><body><script>parent.x=1</script>hi</body></html>");
    expect(doc.startsWith(`<!doctype html><html><head>${CSP_TAG}`)).toBe(true);
    expect(doc.indexOf(CSP_TAG)).toBeLessThan(doc.indexOf("<script"));
    expect(doc).toContain("hi");
    expect(ARTIFACT_CSP).toContain("default-src 'none'");
    expect(ARTIFACT_CSP).toContain("connect-src 'none'");
    expect(ARTIFACT_CSP).not.toContain("http");
  });
  test("markup that tries to get ahead of the CSP cannot: comments, early scripts, <header>, <htmlx>", () => {
    for (const evil of [
      "<!--<head>--><script>new Image().src='https://evil/'</script>",
      "<script>fetch('https://evil/')</script><head></head>",
      "<header><script>1</script></header>",
      "<htmlx><head><script>1</script></head></htmlx>",
    ]) {
      const doc = buildSrcDoc("html", evil);
      expect(doc.indexOf(CSP_TAG)).toBeGreaterThan(-1);
      expect(doc.indexOf(CSP_TAG)).toBeLessThan(doc.indexOf("<script"));
      expect(doc.match(new RegExp(CSP_TAG, "g"))!.length).toBe(1);
    }
  });
  test("an artifact-supplied CSP / refresh / base meta is stripped, as is its doctype", () => {
    const doc = buildSrcDoc("html", `<!DOCTYPE html><html><head><meta http-equiv="Content-Security-Policy" content="default-src *"><meta http-equiv="refresh" content="0;url=https://evil"><base href="https://evil/"></head><body>x</body></html>`);
    expect(doc.match(/http-equiv/gi)!.length).toBe(1);
    expect(doc).not.toContain("default-src *");
    expect(doc).not.toContain("refresh");
    expect(doc).not.toContain("<base");
    expect(doc.match(/<!doctype/gi)!.length).toBe(1);
  });
  test("a fragment without <head> is wrapped so the CSP still applies first", () => {
    const doc = buildSrcDoc("html", "<h1>frag</h1>");
    expect(doc.startsWith(`<!doctype html><html><head>${CSP_TAG}`)).toBe(true);
    expect(doc).toContain("<h1>frag</h1>");
  });
  test("svg is embedded inline in a CSP'd document", () => {
    const doc = buildSrcDoc("svg", "<svg xmlns=\"http://www.w3.org/2000/svg\"><circle r=\"1\"/></svg>");
    expect(doc).toContain("<circle");
    expect(doc).toContain("Content-Security-Policy");
  });
  test("the sandbox never grants same-origin", () => {
    expect(SANDBOX).toBe("allow-scripts allow-forms");
  });
});

describe("highlight", () => {
  test("tokenises keywords, strings, comments and numbers and escapes nothing into HTML", () => {
    const tokens = highlight("select 1 -- note\nfrom t where x = 'a<b'", "sql");
    const kinds = tokens.map((t) => t.kind);
    expect(kinds).toContain("keyword");
    expect(kinds).toContain("number");
    expect(kinds).toContain("comment");
    expect(kinds).toContain("string");
    expect(tokens.map((t) => t.text).join("")).toBe("select 1 -- note\nfrom t where x = 'a<b'"); // lossless
  });
  test("unknown languages fall back to plain text in one token", () => {
    expect(highlight("whatever <x>", "brainfuck")).toEqual([{ kind: "plain", text: "whatever <x>" }]);
  });
});

describe("downloadName", () => {
  test("derives a safe filename with the right extension", () => {
    expect(downloadName("Sales / Q3 chart", "html", undefined)).toBe("sales-q3-chart.html");
    expect(downloadName("query", "code", "python")).toBe("query.py");
    expect(downloadName("notes", "markdown", undefined)).toBe("notes.md");
    expect(downloadName("", "svg", undefined)).toBe("artifact.svg");
  });
});
