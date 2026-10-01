/**
 * Catalyst approval gate — Phase-1 stub of the D9 pipeline (spec fc2ee8af).
 *
 * Blocks every tool call that is not declared read-only (`readOnlyHint`) until
 * the user approves it through the Foundry Agent Protocol. Missing MCP
 * annotations count as destructive + open-world (MCP defaults). In RPC mode
 * `ctx.ui.confirm` becomes an `extension_ui_request`, which the adapter turns
 * into `approval.requested`; the client's `POST /sessions/{id}/responses`
 * answers it. Headless (`FOUNDRY_APPROVAL_MODE=deny-all`, used by /invoke)
 * never asks: un-allow-listed calls are denied and logged (D12).
 *
 * The confirm title is the protocol marker; the message is a JSON envelope the
 * adapter parses (tool, args, risk). A timeout on the dialog makes Pi deny the
 * call by itself when nobody answers (D9 TTL), so no approval can hang a turn.
 */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

export const APPROVAL_TITLE = "catalyst.approval";
const DEFAULT_TIMEOUT_MS = 3_600_000;

type Risk = {
  readOnly: boolean;
  destructive: boolean;
  openWorld: boolean;
  hintsPresent: boolean;
};

function readTimeout(): number {
  const raw = Number(process.env.FOUNDRY_APPROVAL_TIMEOUT_MS ?? DEFAULT_TIMEOUT_MS);
  return Number.isFinite(raw) && raw > 0 ? raw : DEFAULT_TIMEOUT_MS;
}

export default function (pi: ExtensionAPI) {
  const mode = (process.env.FOUNDRY_APPROVAL_MODE ?? "ask").toLowerCase();
  const timeout = readTimeout();

  const riskFor = (toolName: string): Risk => {
    const hints = pi.getAllTools().find((t) => t.name === toolName)?.annotations;
    return {
      readOnly: hints?.readOnlyHint === true,
      destructive: hints?.destructiveHint ?? true,
      openWorld: hints?.openWorldHint ?? true,
      hintsPresent: hints !== undefined,
    };
  };

  const ask = async (
    ctx: any,
    toolCallId: string,
    tool: string,
    args: unknown,
    risk: Risk,
  ): Promise<boolean> => {
    const envelope = JSON.stringify({ v: 1, toolCallId, tool, args, risk, timeoutMs: timeout });
    const ok = await ctx.ui.confirm(APPROVAL_TITLE, envelope, { timeout });
    return ok === true;
  };

  pi.on("tool_call", async (event: any, ctx: any) => {
    const risk = riskFor(event.toolName);
    if (risk.readOnly) return undefined;
    if (mode === "deny-all" || !ctx.hasUI) {
      ctx.ui.notify(`${event.toolName} denied: approvals are unavailable in headless mode`, "warning");
      return { block: true, reason: `${event.toolName} denied: no approval channel (headless)` };
    }
    const approved = await ask(ctx, event.toolCallId ?? "", event.toolName, event.input, risk);
    if (!approved) {
      return { block: true, reason: `${event.toolName} was not approved` };
    }
    return undefined;
  });

  // Exercises the approval round-trip without a model (adapter self-test).
  pi.registerCommand("catalyst-approval-selftest", {
    description: "Round-trip one approval request through the Foundry Agent Protocol",
    handler: async (_args: string, ctx: any) => {
      const risk: Risk = { readOnly: false, destructive: true, openWorld: true, hintsPresent: false };
      const approved = mode === "deny-all" || !ctx.hasUI
        ? false
        : await ask(ctx, "selftest", "selftest", { probe: true }, risk);
      ctx.ui.notify(`catalyst-approval selftest: ${approved ? "approved" : "denied"}`, "info");
    },
  });
}
