/**
 * Pure helpers for the artifact panel (spec fc2ee8af D10).
 *
 * html/svg artifacts render in an `<iframe srcdoc sandbox="allow-scripts allow-forms">`
 * — never `allow-same-origin`, so the frame is an opaque origin that cannot reach
 * the parent document, cookies or storage — and the document itself carries a
 * Content-Security-Policy that forbids every network fetch. Code is tokenised
 * with a small lossless highlighter (no HTML is ever assembled from content:
 * tokens render as React text nodes).
 */

import type { ArtifactKind } from "./turn-reducer";

export const SANDBOX = "allow-scripts allow-forms";
export const ARTIFACT_CSP =
  "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; media-src data: blob:; connect-src 'none'; form-action 'none'; base-uri 'none'";
const CSP_META = `<meta http-equiv="Content-Security-Policy" content="${ARTIFACT_CSP}">`;

/**
 * Policy-bearing tags the artifact may not supply: a second CSP meta (only the
 * first in <head> would count, but ours is first anyway), meta refresh (navigation
 * exfil), and <base> (URL rebasing). Removed textually; the HTML parser then sees
 * only our head.
 */
const STRIP_RE = /<meta\b[^>]*http-equiv[^>]*>|<base\b[^>]*>|<!doctype\b[^>]*>/gi;

/**
 * The frame document is ALWAYS our own wrapper: our <head> with the CSP meta
 * comes first, and the artifact markup is appended after it. The HTML parser
 * ignores a second <html>/<head> (merging them into ours), so nothing the
 * artifact contains — comments, early scripts, look-alike tags — can precede
 * the policy. Head-only elements of the artifact (title, style, script) still
 * work from the body.
 */
export function buildSrcDoc(kind: ArtifactKind, content: string): string {
  const body = content.replace(STRIP_RE, "");
  const svgStyle = kind === "svg" ? "<style>html,body{margin:0;background:transparent}svg{max-width:100%;height:auto}</style>" : "";
  return `<!doctype html><html><head>${CSP_META}<meta charset="utf-8">${svgStyle}</head><body>${body}</body></html>`;
}

export type TokenKind = "keyword" | "string" | "comment" | "number" | "plain";
export interface Token { kind: TokenKind; text: string }

const KEYWORDS: Record<string, string[]> = {
  sql: ["select", "from", "where", "group", "by", "order", "limit", "join", "left", "inner", "on", "as", "and", "or", "not", "insert", "into", "values", "update", "set", "delete", "create", "table", "with", "case", "when", "then", "else", "end", "distinct", "having", "union", "all", "null", "is", "in", "like", "between"],
  python: ["def", "return", "import", "from", "as", "if", "elif", "else", "for", "while", "in", "not", "and", "or", "class", "try", "except", "finally", "with", "lambda", "yield", "None", "True", "False", "pass", "raise", "async", "await"],
  typescript: ["const", "let", "var", "function", "return", "if", "else", "for", "while", "import", "export", "from", "class", "new", "this", "type", "interface", "async", "await", "try", "catch", "finally", "throw", "null", "undefined", "true", "false", "extends", "implements"],
  javascript: ["const", "let", "var", "function", "return", "if", "else", "for", "while", "import", "export", "from", "class", "new", "this", "async", "await", "try", "catch", "finally", "throw", "null", "undefined", "true", "false"],
  bash: ["if", "then", "else", "fi", "for", "do", "done", "while", "case", "esac", "function", "echo", "export", "local", "return"],
  json: ["true", "false", "null"],
  yaml: ["true", "false", "null"],
};
const ALIASES: Record<string, string> = { py: "python", ts: "typescript", tsx: "typescript", js: "javascript", jsx: "javascript", sh: "bash", shell: "bash", zsh: "bash", postgres: "sql", postgresql: "sql", yml: "yaml" };
const LINE_COMMENT: Record<string, string> = { sql: "--", python: "#", bash: "#", yaml: "#", typescript: "//", javascript: "//" };

const TOKEN_RE = /("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`)|(\b\d+(?:\.\d+)?\b)|([A-Za-z_][A-Za-z0-9_]*)/g;

export function highlight(code: string, language: string | undefined): Token[] {
  const lang = language ? (ALIASES[language.toLowerCase()] ?? language.toLowerCase()) : "";
  const keywords = KEYWORDS[lang];
  if (!keywords) return [{ kind: "plain", text: code }];
  const kw = new Set(keywords.map((k) => k.toLowerCase()));
  const caseSensitive = lang !== "sql";
  const comment = LINE_COMMENT[lang];
  const out: Token[] = [];
  const push = (kind: TokenKind, text: string) => {
    if (!text) return;
    const last = out[out.length - 1];
    if (last && last.kind === kind && kind === "plain") out[out.length - 1] = { kind, text: last.text + text };
    else out.push({ kind, text });
  };
  for (const line of code.split(/(?<=\n)/)) {
    const ci = comment ? line.indexOf(comment) : -1;
    const codePart = ci >= 0 ? line.slice(0, ci) : line;
    let i = 0;
    for (const m of codePart.matchAll(TOKEN_RE)) {
      push("plain", codePart.slice(i, m.index));
      if (m[1] !== undefined) push("string", m[1]);
      else if (m[2] !== undefined) push("number", m[2]);
      else {
        const word = m[3];
        push(kw.has(caseSensitive ? word : word.toLowerCase()) && (caseSensitive ? keywords.includes(word) : true) ? "keyword" : "plain", word);
      }
      i = (m.index ?? 0) + m[0].length;
    }
    push("plain", codePart.slice(i));
    if (ci >= 0) push("comment", line.slice(ci));
  }
  return out;
}

const EXT: Record<string, string> = { python: "py", typescript: "ts", javascript: "js", bash: "sh", sql: "sql", json: "json", yaml: "yaml", markdown: "md", html: "html", css: "css", rust: "rs", go: "go", java: "java", r: "r", csv: "csv" };

export function downloadName(title: string, kind: ArtifactKind, language: string | undefined): string {
  const base = title.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "") || "artifact";
  const ext = kind === "html" ? "html" : kind === "svg" ? "svg" : kind === "markdown" ? "md" : EXT[(language ?? "").toLowerCase()] ?? "txt";
  return `${base}.${ext}`;
}
