import { describe, expect, test } from "vitest";
import { ARTIFACT_CSP, buildSrcDoc, downloadName, highlight, SANDBOX } from "@/lib/artifact-view";

describe("buildSrcDoc", () => {
  test("html gets a CSP meta as the first head child and keeps its body", () => {
    const doc = buildSrcDoc("html", "<html><head><title>t</title></head><body><script>parent.x=1</script>hi</body></html>");
    expect(doc.indexOf(`<meta http-equiv="Content-Security-Policy"`)).toBeGreaterThan(-1);
    expect(doc.indexOf(`<meta http-equiv="Content-Security-Policy"`)).toBeLessThan(doc.indexOf("<title>"));
    expect(doc).toContain("hi</body>");
    expect(ARTIFACT_CSP).toContain("default-src 'none'");
    expect(ARTIFACT_CSP).toContain("connect-src 'none'");
    expect(ARTIFACT_CSP).not.toContain("http");
  });
  test("a fragment without <head> is wrapped so the CSP still applies first", () => {
    const doc = buildSrcDoc("html", "<h1>frag</h1>");
    expect(doc.startsWith("<!doctype html><html><head><meta http-equiv=\"Content-Security-Policy\"")).toBe(true);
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
