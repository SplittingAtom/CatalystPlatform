/**
 * Catalyst approval gate — the D9 pipeline in Pi's tool_call hook (spec fc2ee8af).
 *
 * The control plane materializes the session's policy (mode, tool rules in
 * platform → workspace → user order, headless flag, TTL) to the file named by
 * FOUNDRY_POLICY_FILE before every turn; `decide()` (catalyst-policy.ts)
 * evaluates it with the tool's MCP annotations. `ask` becomes a `confirm`
 * dialog (RPC extension_ui_request) the adapter turns into
 * `approval.requested`; the dialog's timeout is the approval TTL, so an
 * unanswered request is denied by Pi itself. `deny` blocks with a reason and
 * notifies. There is no bypass mode. Without a policy file the gate falls back
 * to ask-on-write (or deny-all when headless).
 */
import { readFileSync } from "node:fs";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { decide, normalizeMode, type Policy } from "./catalyst-policy.ts";

export const APPROVAL_TITLE = "catalyst.approval";
const DEFAULT_TIMEOUT_MS = 3_600_000;

function readTimeout(policy: Policy | undefined): number {
  const fromPolicy = Number((policy as any)?.ttl_ms);
  if (Number.isFinite(fromPolicy) && fromPolicy > 0) return fromPolicy;
  const raw = Number(process.env.FOUNDRY_APPROVAL_TIMEOUT_MS ?? DEFAULT_TIMEOUT_MS);
  return Number.isFinite(raw) && raw > 0 ? raw : DEFAULT_TIMEOUT_MS;
}

function loadPolicy(headlessEnv: boolean): Policy {
  const path = process.env.FOUNDRY_POLICY_FILE;
  if (path) {
    try {
      const raw = JSON.parse(readFileSync(path, "utf8"));
      return { mode: normalizeMode(raw.mode), rules: Array.isArray(raw.rules) ? raw.rules : [],
               headless: raw.headless === true || headlessEnv, ask_floor: raw.ask_floor !== false, ...(raw.ttl_ms ? { ttl_ms: raw.ttl_ms } : {}) } as Policy;
    } catch (e) {
      // No policy (yet) or unreadable: fall back to the conservative default.
      if ((e as NodeJS.ErrnoException)?.code !== "ENOENT") {
        process.stderr.write(`catalyst-approval: policy file unreadable (${String(e)}); using ask-on-write\n`);
      }
    }
  }
  return { mode: "ask-on-write", rules: [], headless: headlessEnv, ask_floor: true };
}

export default function (pi: ExtensionAPI) {
  const headlessEnv = (process.env.FOUNDRY_APPROVAL_MODE ?? "ask").toLowerCase() === "deny-all";

  const hintsFor = (toolName: string) => pi.getAllTools().find((t) => t.name === toolName)?.annotations;

  const ask = async (ctx: any, policy: Policy, toolCallId: string, tool: string, args: unknown, decision: ReturnType<typeof decide>): Promise<boolean> => {
    const timeout = readTimeout(policy);
    const envelope = JSON.stringify({ v: 2, toolCallId, tool, args, risk: decision.risk, reason: decision.reason, mode: policy.mode, timeoutMs: timeout });
    const ok = await ctx.ui.confirm(APPROVAL_TITLE, envelope, { timeout });
    return ok === true;
  };

  pi.on("tool_call", async (event: any, ctx: any) => {
    const policy = loadPolicy(headlessEnv || !ctx.hasUI);
    const decision = decide(policy, event.toolName, event.input, hintsFor(event.toolName));
    if (decision.action === "allow") return undefined;
    if (decision.action === "deny") {
      ctx.ui.notify(`${event.toolName} denied: ${decision.reason}`, "warning");
      return { block: true, reason: `${event.toolName} denied: ${decision.reason}` };
    }
    const approved = await ask(ctx, policy, event.toolCallId ?? "", event.toolName, event.input, decision);
    if (!approved) {
      return { block: true, reason: `${event.toolName} was not approved (${decision.reason})` };
    }
    return undefined;
  });

  // Exercises the approval round-trip without a model (adapter self-test).
  pi.registerCommand("catalyst-approval-selftest", {
    description: "Round-trip one approval request through the Foundry Agent Protocol",
    handler: async (_args: string, ctx: any) => {
      const policy = loadPolicy(headlessEnv || !ctx.hasUI);
      const decision = decide(policy, "selftest", { probe: true }, undefined);
      const approved = decision.action === "ask" ? await ask(ctx, policy, "selftest", "selftest", { probe: true }, decision) : decision.action === "allow";
      ctx.ui.notify(`catalyst-approval selftest: ${approved ? "approved" : "denied"} (mode ${policy.mode}, rules ${policy.rules.length})`, "info");
    },
  });
}
