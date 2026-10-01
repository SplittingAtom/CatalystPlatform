import { describe, expect, test } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { AgentsRail } from "@/components/agents/agents-rail";
import { SessionView } from "@/components/agents/session-view";
import { makeApprovalCard } from "@/components/agents/approval-card";
import { ToolCard, toolRisk } from "@/components/agents/tool-card";
import type { ToolCallMessagePartProps } from "@assistant-ui/react";

const noop = () => {};
const railProps = {
  workspaces: ["foundry-demo", "analytics-team"], workspaceRef: "foundry-demo", onWorkspace: noop,
  agent: { id: "a1", slug: "x", status: "stopped" }, agentStatus: "stopped",
  definitions: [{ id: "d1", scope: "gallery" as const, slug: "lake-analyst", version: 2, frontmatter: { name: "Lake Analyst" } }],
  sessions: [{ id: "s1", title: "Top namespaces", created_at: "2026-10-01T05:00:00Z" }, { id: "s2", title: null, created_at: "2026-10-01T04:00:00Z" }],
  selectedSessionId: "s1", onSelectSession: noop, onNewSession: noop, canStart: true, query: "", onQuery: noop, loading: false, error: null,
};

describe("AgentsRail", () => {
  test("shows the hibernated indicator, the effective agents and the sessions with the active one marked", () => {
    const html = renderToStaticMarkup(<AgentsRail {...railProps} />);
    expect(html).toContain("your agent is hibernated");
    expect(html).toContain("Lake Analyst");
    expect(html).toContain("gallery · v2");
    expect(html).toContain("Top namespaces");
    expect(html).toContain("Session · 2026-10-01 04:00");
    expect(html).toMatch(/aria-current="true"[^>]*>Top namespaces/);
  });

  test("empty states and errors", () => {
    const html = renderToStaticMarkup(<AgentsRail {...railProps} agent={null} definitions={[]} sessions={[]} error="compute returned 503" />);
    expect(html).toContain("No agents yet");
    expect(html).toContain("No sessions yet");
    expect(html).toContain("compute returned 503");
    expect(html).toContain("no agent yet");
  });
});

describe("SessionView shell", () => {
  test("empty state without a session, loading text while the record loads", () => {
    const none = renderToStaticMarkup(<SessionView agent={railProps.agent} sessionId={null} loading={false} />);
    expect(none).toContain("Pick a session or start a new one");
    const loading = renderToStaticMarkup(<SessionView agent={railProps.agent} sessionId="s1" loading={true} />);
    expect(loading).toContain("Loading session…");
  });
});

const partProps = (over: Partial<ToolCallMessagePartProps>): ToolCallMessagePartProps =>
  ({ type: "tool-call", toolCallId: "c1", toolName: "bash", args: { command: "ls" }, argsText: '{"command":"ls"}', status: { type: "complete" },
     addResult: () => {}, resume: () => {}, respondToApproval: async () => {}, ...over }) as unknown as ToolCallMessagePartProps;

describe("ToolCard", () => {
  test("risk badges: read-only MCP reads, lake SQL, allow-listed writes", () => {
    expect(toolRisk("mcp__catalyst__list_namespaces").label).toBe("read-only");
    expect(toolRisk("mcp__catalyst__query_sql").label).toBe("lake SQL");
    expect(toolRisk("bash").label).toBe("write · allow-listed");
    expect(toolRisk("something_else").label).toBe("allowed");
  });
  test("renders name, args and result; running state has no result", () => {
    const done = renderToStaticMarkup(<ToolCard {...partProps({ result: "a.txt" })} />);
    expect(done).toContain("bash");
    expect(done).toContain("a.txt");
    expect(done).toContain("done");
    const running = renderToStaticMarkup(<ToolCard {...partProps({ status: { type: "running" } })} />);
    expect(running).toContain("running…");
  });
});

describe("ApprovalCard", () => {
  const Card = makeApprovalCard(async () => {});
  const args = { approval_id: "ui-1", tool: "write", args: { path: "/x" }, status: "pending", args_hash: "h", expires_at: "2026-10-01T06:00:00Z", reason: "mode ask-on-write", risk: { readOnlyHint: false, destructiveHint: true } };
  test("pending: Allow / Deny / remember controls, reason, risk and expiry", () => {
    const html = renderToStaticMarkup(<Card {...partProps({ toolName: "catalyst.approval", args })} />);
    for (const s of ["Allow", "Deny", "approve and remember", "mode ask-on-write", "destructive", "expires 2026-10-01T06:00:00Z", 'data-status="pending"']) expect(html).toContain(s);
  });
  test("settled: no buttons, outcome badge", () => {
    const html = renderToStaticMarkup(<Card {...partProps({ toolName: "catalyst.approval", args: { ...args, status: "expired", message: "expired after 3600000 ms" } })} />);
    expect(html).not.toContain(">Allow<");
    expect(html).toContain("expired · denied");
    expect(html).toContain("expired after 3600000 ms");
  });
});
