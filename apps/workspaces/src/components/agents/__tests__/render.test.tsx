import { describe, expect, test } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { AgentsRail } from "@/components/agents/agents-rail";
import { SessionView } from "@/components/agents/session-view";
import { makeApprovalCard } from "@/components/agents/approval-card";
import { ToolCard, toolRisk } from "@/components/agents/tool-card";
import { ArtifactPanel } from "@/components/agents/artifact-panel";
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
    expect(toolRisk("bash").label).toBe("write");
    expect(toolRisk("something_else").label).toBe("tool");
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


describe("ArtifactPanel", () => {
  const items = [
    { id: "m1", kind: "html" as const, title: "Chart", bytes: 27, language: undefined, content: "<html><body>hi</body></html>", createdAt: "2026-10-01T05:00:00Z" },
    { id: "m2", kind: "code" as const, title: "query", bytes: 8, language: "sql", content: "select 1", createdAt: "2026-10-01T05:01:00Z" },
  ];
  test("empty state without artifacts", () => {
    const html = renderToStaticMarkup(<ArtifactPanel artifacts={[]} selectedId={null} onSelect={noop} loadBody={async () => ""} />);
    expect(html).toContain("Charts, pages and code your agent creates will open here.");
  });
  test("html artifact renders in a sandboxed srcdoc iframe without allow-same-origin", () => {
    const html = renderToStaticMarkup(<ArtifactPanel artifacts={items} selectedId="m1" onSelect={noop} loadBody={async () => ""} />);
    expect(html).toMatch(/<iframe[^>]*sandbox="allow-scripts allow-forms"/);
    expect(html).not.toContain("allow-same-origin");
    expect(html).toMatch(/<iframe[^>]*srcdoc="[^"]*Content-Security-Policy/i); // React emits srcDoc; browsers match case-insensitively
    expect(html).toContain("Chart");
    expect(html).toContain("query");
  });
  test("code artifact shows highlighted tokens with copy and download", () => {
    const html = renderToStaticMarkup(<ArtifactPanel artifacts={items} selectedId="m2" onSelect={noop} loadBody={async () => ""} />);
    expect(html).toMatch(/data-token="keyword"[^>]*>select</);
    expect(html).toContain("Copy");
    expect(html).toMatch(/download="query\.sql"/);
  });
});

import { AgentForm } from "@/components/agents/agent-form";
import { SettingsFields } from "@/components/agents/settings-fields";
import { emptyDraft, validateDraft } from "@/lib/agent-editor";

describe("AgentForm", () => {
  test("renders inline errors next to the fields they belong to", () => {
    const draft = { ...emptyDraft(), slug: "Bad!", name: "", model: "catalyst/nope" };
    const html = renderToStaticMarkup(<AgentForm draft={draft} errors={validateDraft(draft, ["catalyst/code"])} aliases={["catalyst/code"]} onChange={noop} slugLocked={false} />);
    expect(html).toMatch(/data-error-for="slug"[^>]*>slug must be lowercase/);
    expect(html).toMatch(/data-error-for="name"[^>]*>name is required/);
    expect(html).toMatch(/data-error-for="model"[^>]*>model alias &#x27;catalyst\/nope&#x27; is not in the gateway catalog/);
    expect(html).toContain('<option value="catalyst/code"');
  });
  test("the slug is locked when editing an existing definition", () => {
    const html = renderToStaticMarkup(<AgentForm draft={{ ...emptyDraft(), slug: "x", name: "X" }} errors={{}} aliases={null} onChange={noop} slugLocked />);
    expect(html).toMatch(/<input id="slug"[^>]*disabled/);
    expect(html).toContain("catalog unavailable");
  });
});

describe("SettingsFields", () => {
  const effective = {
    workspace_ref: "foundry-demo",
    precedence: ["user_workspace", "user_global", "workspace", "platform"] as Array<"user_workspace" | "user_global" | "workspace" | "platform">,
    fields: {
      default_agent_id: { value: null, source: "platform" as const },
      default_model: { value: "catalyst/reasoning", source: "workspace" as const },
      approval_mode: { value: "ask-all", source: "user_workspace" as const },
      enabled_skills: { value: [], source: "platform" as const },
      enabled_connections: { value: ["c1"], source: "user_global" as const },
      ui_prefs: { value: {}, source: "platform" as const },
    },
  };
  test("every field shows its provenance badge; the toggle reflects an existing override", () => {
    const html = renderToStaticMarkup(<SettingsFields workspaceRef="foundry-demo" effective={effective} override={{ approval_mode: "ask-all" }} aliases={["catalyst/code"]} onWrite={async () => {}} />);
    expect(html).toMatch(/data-field="default_model"[\s\S]*?data-source="workspace"[^>]*>inherited from workspace/);
    expect(html).toMatch(/data-field="approval_mode"[\s\S]*?data-source="user_workspace"[^>]*>your override for this workspace/);
    expect(html).toMatch(/data-field="enabled_connections"[\s\S]*?data-source="user_global"/);
    expect(html).toMatch(/data-testid="per-workspace-toggle"[^>]*checked/);
    expect(html).toContain("c1");
  });
  test("without an override the toggle is off and edits target the user defaults", () => {
    const html = renderToStaticMarkup(<SettingsFields workspaceRef="foundry-demo" effective={effective} override={null} aliases={[]} onWrite={async () => {}} />);
    expect(html).not.toMatch(/data-testid="per-workspace-toggle"[^>]*checked/);
    expect(html).toContain("edits write your defaults for every workspace");
  });
});

describe("AgentsRail actions", () => {
  test("definitions get a Use button and the section links to the editor and settings", () => {
    const html = renderToStaticMarkup(<AgentsRail {...railProps} onUseDefinition={noop} />);
    expect(html).toContain('aria-label="Use Lake Analyst"');
    expect(html).toContain('href="/agents/editor"');
    expect(html).toContain('href="/agents/settings"');
  });
});
