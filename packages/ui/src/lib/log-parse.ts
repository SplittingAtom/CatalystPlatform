/**
 * Pure log-line parsing for the streaming LogViewer (spec 18a40ef3): ANSI SGR
 * color/style spans and heuristic level detection over raw pod stdout.
 *
 * Hand-rolled on purpose — the viewer needs only the SGR subset (colors +
 * bold/dim/italic/underline), and a parser this small beats a dependency.
 * Non-SGR escape sequences (cursor movement, OSC titles) are stripped.
 */

export interface LogSpan {
  text: string;
  /** CSS color for the foreground, if an ANSI color is active. */
  color?: string;
  /** CSS color for the background, if an ANSI background is active. */
  background?: string;
  bold?: boolean;
  dim?: boolean;
  italic?: boolean;
  underline?: boolean;
}

export type LogLevel = "error" | "warn" | "info" | "debug";

/** ANSI 16-color palette, tuned to stay legible on light AND dark themes. */
const ANSI_16: Record<number, string> = {
  30: "#6b7280", 31: "#dc2626", 32: "#16a34a", 33: "#ca8a04",
  34: "#2563eb", 35: "#c026d3", 36: "#0891b2", 37: "#9ca3af",
  90: "#6b7280", 91: "#ef4444", 92: "#22c55e", 93: "#eab308",
  94: "#3b82f6", 95: "#d946ef", 96: "#06b6d4", 97: "#d1d5db",
};

/** xterm-256 index → CSS color (6x6x6 cube + grayscale ramp above the 16). */
function ansi256(n: number): string | undefined {
  if (n < 16) return ANSI_16[n < 8 ? 30 + n : 90 + (n - 8)];
  if (n <= 231) {
    const c = n - 16;
    const step = (v: number) => (v === 0 ? 0 : 55 + v * 40);
    const r = step(Math.floor(c / 36));
    const g = step(Math.floor((c % 36) / 6));
    const b = step(c % 6);
    return `rgb(${r},${g},${b})`;
  }
  if (n <= 255) {
    const v = 8 + (n - 232) * 10;
    return `rgb(${v},${v},${v})`;
  }
  return undefined;
}

interface SgrState {
  color?: string;
  background?: string;
  bold?: boolean;
  dim?: boolean;
  italic?: boolean;
  underline?: boolean;
}

/** Apply one SGR parameter list to a style state, returning a NEW state. */
function applySgr(state: SgrState, params: number[]): SgrState {
  let next = { ...state };
  for (let i = 0; i < params.length; i++) {
    const p = params[i];
    if (p === 0) next = {};
    else if (p === 1) next = { ...next, bold: true };
    else if (p === 2) next = { ...next, dim: true };
    else if (p === 3) next = { ...next, italic: true };
    else if (p === 4) next = { ...next, underline: true };
    else if (p === 22) next = { ...next, bold: undefined, dim: undefined };
    else if (p === 23) next = { ...next, italic: undefined };
    else if (p === 24) next = { ...next, underline: undefined };
    else if ((p >= 30 && p <= 37) || (p >= 90 && p <= 97)) next = { ...next, color: ANSI_16[p] };
    else if (p === 39) next = { ...next, color: undefined };
    else if ((p >= 40 && p <= 47) || (p >= 100 && p <= 107))
      next = { ...next, background: ANSI_16[p - 10] };
    else if (p === 49) next = { ...next, background: undefined };
    else if (p === 38 || p === 48) {
      // Extended color: 38;5;n (256) or 38;2;r;g;b (truecolor).
      const key = p === 38 ? "color" : "background";
      if (params[i + 1] === 5 && params[i + 2] != null) {
        next = { ...next, [key]: ansi256(params[i + 2]) };
        i += 2;
      } else if (params[i + 1] === 2 && params[i + 4] != null) {
        next = { ...next, [key]: `rgb(${params[i + 2]},${params[i + 3]},${params[i + 4]})` };
        i += 4;
      }
    }
    // Anything else (blink, inverse, …) is ignored, not an error.
  }
  return next;
}

// CSI sequence at the string head: ESC [ params final-byte.
// eslint-disable-next-line no-control-regex
const CSI_RE = /\x1b\[([0-9;]*)([A-Za-z])/;

/** Remove every ANSI escape sequence, keeping only printable text. */
export function stripAnsi(line: string): string {
  // eslint-disable-next-line no-control-regex
  return line.replace(/\x1b(?:\[[0-9;?]*[A-Za-z]|\][^\x07\x1b]*(?:\x07|\x1b\\)?|[@-Z\\-_])/g, "");
}

/**
 * Split a raw line into styled spans. Unstyled input returns a single span,
 * so callers can render the common case with zero overhead.
 */
export function parseAnsiSpans(line: string): LogSpan[] {
  if (!line.includes("\x1b")) return [{ text: line }];
  const spans: LogSpan[] = [];
  let state: SgrState = {};
  let rest = line;
  while (rest.length > 0) {
    const esc = rest.indexOf("\x1b");
    if (esc === -1) {
      spans.push({ text: stripAnsi(rest), ...state });
      break;
    }
    if (esc > 0) spans.push({ text: rest.slice(0, esc), ...state });
    const m = CSI_RE.exec(rest.slice(esc));
    if (m && m.index === 0) {
      if (m[2] === "m") {
        const params = m[1] === "" ? [0] : m[1].split(";").map((s) => Number(s || "0"));
        state = applySgr(state, params);
      }
      rest = rest.slice(esc + m[0].length);
    } else {
      // OSC or a lone escape — strip it wholesale and continue.
      const cleaned = stripAnsi(rest.slice(esc));
      rest = cleaned === rest.slice(esc) ? rest.slice(esc + 1) : cleaned;
    }
  }
  return spans.filter((s) => s.text.length > 0);
}

// Word tokens match case-insensitively; the single-letter bracket forms
// ("[E 10:22 ServerApp]", tornado/jupyter style) stay case-sensitive so a
// lowercase "[i " in ordinary prose cannot masquerade as a level.
const LEVEL_PATTERNS: Array<[LogLevel, RegExp, RegExp]> = [
  ["error", /\b(?:ERROR|ERR|FATAL|CRITICAL|EXCEPTION|PANIC)\b|\bTraceback \(most recent call last\)/i, /\[E[\s\]]/],
  ["warn", /\b(?:WARN|WARNING)\b/i, /\[W[\s\]]/],
  ["debug", /\b(?:DEBUG|TRACE)\b/i, /\[D[\s\]]/],
  ["info", /\b(?:INFO|NOTICE)\b/i, /\[I[\s\]]/],
];

/**
 * Heuristic severity of a raw line, for row highlighting. ANSI is stripped
 * first so a colored "ERROR" still matches. Returns undefined when no level
 * token is present — most lines — so the viewer leaves them unstyled.
 */
export function detectLevel(line: string): LogLevel | undefined {
  const plain = line.includes("\x1b") ? stripAnsi(line) : line;
  // Only scan the head of the line: level tokens live in the prefix, and a
  // 100KB payload line should not cost a 4-regex full scan.
  const head = plain.slice(0, 160);
  for (const [level, word, bracket] of LEVEL_PATTERNS) {
    if (word.test(head) || bracket.test(head)) return level;
  }
  return undefined;
}

/**
 * Split a k8s `timestamps=true` line into its RFC3339 prefix and the rest.
 * Lines without a leading timestamp come back untouched.
 */
export function splitK8sTimestamp(line: string): { ts?: string; text: string } {
  const m = /^(\d{4}-\d{2}-\d{2}T[0-9:.]+Z?)\s/.exec(line);
  return m ? { ts: m[1], text: line.slice(m[0].length) } : { text: line };
}
