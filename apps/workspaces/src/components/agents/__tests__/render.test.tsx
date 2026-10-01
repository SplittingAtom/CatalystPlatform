import { describe, expect, test } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { AgentsRail } from "@/components/agents/agents-rail";
import { SessionView } from "@/components/agents/session-view";
import { Transcript } from "@/components/agents/transcript";
import { initialTurnState } from "@/lib/turn-reducer";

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

describe("SessionView", () => {
  test("renders the waking banner while runtime.waking is in flight", () => {
    const state = { ...initialTurnState(), waking: true, running: true };
    const html = renderToStaticMarkup(<SessionView agent={railProps.agent} agentStatus="stopped" sessionId="s1" state={state} loading={false} onSend={noop} />);
    expect(html).toContain("Waking your agent");
    expect(html).not.toContain('data-testid="hibernated"');
  });

  test("the composer is disabled while the session record is still loading", () => {
    const html = renderToStaticMarkup(<SessionView agent={railProps.agent} agentStatus="ready" sessionId="s1" state={initialTurnState()} loading={true} onSend={noop} />);
    expect(html).toMatch(/<textarea[^>]*disabled/);
  });

  test("renders the hibernated hint when idle on a stopped pod, and the empty state without a session", () => {
    const idle = renderToStaticMarkup(<SessionView agent={railProps.agent} agentStatus="stopped" sessionId="s1" state={initialTurnState()} loading={false} onSend={noop} />);
    expect(idle).toContain("Your agent is hibernated");
    const none = renderToStaticMarkup(<SessionView agent={railProps.agent} agentStatus="ready" sessionId={null} state={initialTurnState()} loading={false} onSend={noop} />);
    expect(none).toContain("Pick a session or start a new one");
  });
});

describe("Transcript", () => {
  test("renders every entry kind", () => {
    const html = renderToStaticMarkup(
      <Transcript entries={[
        { kind: "user", id: "u", text: "hi" },
        { kind: "assistant", id: "a", text: "hello" },
        { kind: "tool", id: "c1", tool: "bash", args: { command: "ls" }, result: "a.txt", isError: false, done: true },
        { kind: "approval", id: "p1", tool: "write", args: { path: "/x" }, status: "pending", expiresAt: "2026-10-01T06:00:00Z" },
        { kind: "system", id: "n1", level: "error", text: "stream interrupted" },
        { kind: "turn", id: "t1", status: "completed", usage: { tokens_in: 10, tokens_out: 2 } },
      ]} />,
    );
    for (const s of ["hi", "hello", "bash", "awaiting approval", "Expires 2026-10-01T06:00:00Z", "stream interrupted", "turn completed · 10→2 tokens"]) expect(html).toContain(s);
  });
});
