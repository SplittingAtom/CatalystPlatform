/**
 * Catalyst approval policy (spec fc2ee8af D9) — the pure decision function.
 *
 * Order: platform deny → workspace deny/ask → annotation risk (MCP hints, or
 * BUILTIN_HINTS for Pi's own tools; missing = destructive + open-world) → user
 * allow rules → ask. Modes:
 * `ask-on-write` (default; read-only tools run), `ask-all` (every call asks),
 * `auto` (only allow-listed calls run; the rest ask, or are DENIED when the
 * session is headless). There is no bypass mode. Shared-lake DDL/DML through
 * `query_sql` has an ask floor no mode or allow rule lowers.
 */

export type Effect = "deny" | "ask" | "allow";
export type Mode = "ask-on-write" | "ask-all" | "auto";

export interface ToolRule {
  scope: "platform" | "workspace" | "user";
  effect: Effect;
  tool_glob: string;
  arg_pattern?: string | null;
}

export interface Policy {
  mode: Mode;
  rules: ToolRule[];
  headless?: boolean;
  ask_floor?: boolean; // default true
}

export interface Hints {
  readOnlyHint?: boolean;
  destructiveHint?: boolean;
  openWorldHint?: boolean;
}

export interface Risk {
  readOnly: boolean;
  destructive: boolean;
  openWorld: boolean;
  hintsPresent: boolean;
  lakeWrite: boolean;
}

export interface Decision {
  action: "allow" | "deny" | "ask";
  reason: string;
  risk: Risk;
  rule?: ToolRule;
}

const MODES: Mode[] = ["ask-on-write", "ask-all", "auto"];
const LAKE_WRITE_RE = /^\s*(with\b[\s\S]*?\b)?(insert|update|delete|merge|replace|truncate|drop|alter|create|grant|revoke|call)\b/i;

export function normalizeMode(raw: unknown): Mode {
  const m = String(raw ?? "").toLowerCase();
  return (MODES as string[]).includes(m) ? (m as Mode) : "ask-on-write";
}

export function globToRegExp(glob: string): RegExp {
  const escaped = glob.replace(/[.+^${}()|[\]\\]/g, "\\$&").replace(/\*/g, ".*").replace(/\?/g, ".");
  return new RegExp(`^${escaped}$`, "i");
}

/** Lake writes: any DDL/DML statement sent through a query_sql tool. */
export function isLakeWrite(toolName: string, args: unknown): boolean {
  if (!/(^|__)query_sql$/i.test(toolName)) return false;
  const a = (args ?? {}) as Record<string, unknown>;
  const sql = String(a.sql ?? a.query ?? a.statement ?? "");
  // strip leading comments
  const body = sql.replace(/^(\s*(--[^\n]*\n|\/\*[\s\S]*?\*\/))*/, "");
  return LAKE_WRITE_RE.test(body);
}

/**
 * Pi's built-in tools carry no MCP annotations, so without this table every
 * `read` would ask in ask-on-write. Only the four that never touch state are
 * read-only; the rest are explicitly writes (so an MCP tool named e.g. `bash`
 * cannot inherit a laxer rating either). Unknown tools stay risky.
 */
export const BUILTIN_HINTS: Readonly<Record<string, Readonly<Hints>>> = Object.freeze({
  read: { readOnlyHint: true, destructiveHint: false, openWorldHint: false },
  grep: { readOnlyHint: true, destructiveHint: false, openWorldHint: false },
  find: { readOnlyHint: true, destructiveHint: false, openWorldHint: false },
  ls: { readOnlyHint: true, destructiveHint: false, openWorldHint: false },
  bash: { readOnlyHint: false, destructiveHint: true, openWorldHint: true },
  powershell: { readOnlyHint: false, destructiveHint: true, openWorldHint: true },
  write: { readOnlyHint: false, destructiveHint: true, openWorldHint: false },
  edit: { readOnlyHint: false, destructiveHint: true, openWorldHint: false },
});

export function riskFor(toolName: string, hints: Hints | undefined, args: unknown): Risk {
  const effective = hints ?? BUILTIN_HINTS[toolName];
  return {
    readOnly: effective?.readOnlyHint === true,
    destructive: effective?.destructiveHint ?? true,
    openWorld: effective?.openWorldHint ?? true,
    hintsPresent: effective !== undefined,
    lakeWrite: isLakeWrite(toolName, args),
  };
}

function canonicalArgs(args: unknown): string {
  const sort = (v: unknown): unknown =>
    Array.isArray(v) ? v.map(sort) : v && typeof v === "object"
      ? Object.fromEntries(Object.keys(v as object).sort().map((k) => [k, sort((v as Record<string, unknown>)[k])]))
      : v;
  return JSON.stringify(sort(args ?? {}));
}

function ruleMatches(rule: ToolRule, toolName: string, args: unknown): boolean {
  if (!globToRegExp(rule.tool_glob).test(toolName)) return false;
  if (!rule.arg_pattern) return true;
  try {
    return new RegExp(rule.arg_pattern).test(canonicalArgs(args));
  } catch {
    return false; // a broken pattern never matches (fail closed for allow, harmless for deny since deny without args still applies below)
  }
}

export function decide(policy: Policy, toolName: string, args: unknown, hints: Hints | undefined): Decision {
  const risk = riskFor(toolName, hints, args);
  const rules = policy.rules ?? [];
  const mode = normalizeMode(policy.mode);
  const headless = policy.headless === true;
  const askFloor = policy.ask_floor !== false;

  // 1. platform deny
  for (const r of rules) {
    if (r.scope === "platform" && r.effect === "deny" && ruleMatches(r, toolName, args)) {
      return { action: "deny", reason: `denied by platform policy (${r.tool_glob})`, risk, rule: r };
    }
  }
  // 2. workspace deny / ask
  for (const r of rules) {
    if (r.scope === "workspace" && r.effect === "deny" && ruleMatches(r, toolName, args)) {
      return { action: "deny", reason: `denied by workspace policy (${r.tool_glob})`, risk, rule: r };
    }
  }
  let workspaceAsk: ToolRule | undefined;
  for (const r of rules) {
    if (r.scope === "workspace" && r.effect === "ask" && ruleMatches(r, toolName, args)) { workspaceAsk = r; break; }
  }
  // 2b. the lake-write ask floor: nothing below lowers it
  if (askFloor && risk.lakeWrite) {
    return headless
      ? { action: "deny", reason: "lake write (DDL/DML) needs approval; headless sessions cannot approve", risk }
      : { action: "ask", reason: "shared-lake write (DDL/DML) always asks", risk };
  }
  if (workspaceAsk) {
    return headless
      ? { action: "deny", reason: `workspace policy requires approval (${workspaceAsk.tool_glob}); headless`, risk, rule: workspaceAsk }
      : { action: "ask", reason: `workspace policy requires approval (${workspaceAsk.tool_glob})`, risk, rule: workspaceAsk };
  }
  // 3. annotation risk + mode
  const needsApproval = mode === "ask-all" || mode === "auto" || !risk.readOnly;
  if (!needsApproval) {
    return { action: "allow", reason: "read-only tool", risk };
  }
  // 4. user allow rules (also workspace allow rules)
  for (const r of rules) {
    if ((r.scope === "user" || r.scope === "workspace") && r.effect === "allow" && ruleMatches(r, toolName, args)) {
      return { action: "allow", reason: `allowed by ${r.scope} rule (${r.tool_glob})`, risk, rule: r };
    }
  }
  // 5. ask (or deny when nobody can answer)
  if (headless) {
    return { action: "deny", reason: `${toolName} is not allow-listed; headless sessions deny instead of asking`, risk };
  }
  return { action: "ask", reason: mode === "ask-all" ? "ask-all mode" : mode === "auto" ? "auto mode: not allow-listed" : "tool is not read-only", risk };
}
