import { describe, expect, test } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { AgentsRail } from "@/components/agents/agents-rail";
import { SessionView } from "@/components/agents/session-view";
import { makeApprovalCard } from "@/components/agents/approval-card";
import { ToolCard, toolRisk } from "@/components/agents/tool-card";
import { ArtifactPanel } from "@/components/agents/artifact-panel";
import { ConnectionList } from "@/components/agents/connection-list";
import { ConsentPanel } from "@/components/agents/consent-panel";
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
    expect(toolRisk("mcp__catalyst__query_sql_readonly").label).toBe("read-only");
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
  test("definitions get Use + Edit/Fork actions and the section links to the editor (settings etc. live in the subnav)", () => {
    const html = renderToStaticMarkup(<AgentsRail {...railProps} onUseDefinition={noop} />);
    expect(html).toContain('aria-label="Use Lake Analyst"');
    // every row carries a visible edit path: personal agents edit in place, gallery/shared ones fork
    expect(html).toContain("Manage agents");
    expect(html).toMatch(/href="\/agents\/editor\?(id|fork)=/);
    expect(html).toContain('href="/agents/editor"');
  });
});


import { SkillList } from "@/components/agents/skill-list";
import { SkillEditor, validateSkillDraft } from "@/components/agents/skill-editor";
import { SkillViewer, orderSkillFiles, splitFrontmatter } from "@/components/agents/skill-viewer";
import { effectiveSkills, forkSkillSlug, isSkillEnabled, toggleDisabledSkillIds } from "@/lib/agents";

describe("skills", () => {
  const rows = [
    { id: "c1", scope: "catalog" as const, slug: "lake-recipes", version: 1, name: "Lake recipes", description: "d", frontmatter: { files: ["SKILL.md", "scripts/lake_hello.sh"] }, bundle_ref: "r", source: "seed", created_at: "2026-10-01T00:00:00Z" },
    { id: "p1", scope: "personal" as const, slug: "mine", version: 1, name: "Mine", description: "d", frontmatter: {}, bundle_ref: "r", source: "db", created_at: "2026-10-01T00:00:00Z" },
    { id: "p2", scope: "personal" as const, slug: "mine", version: 2, name: "Mine", description: "d", frontmatter: {}, bundle_ref: "r", source: "db", created_at: "2026-10-01T00:00:00Z" },
    { id: "x", scope: "workspace" as const, slug: "gone", version: 1, name: "Gone", description: "d", frontmatter: {}, bundle_ref: "r", source: "db", created_at: "2026-10-01T00:00:00Z", deprecated_at: "2026-10-01T01:00:00Z" },
  ];
  test("effectiveSkills keeps the latest live version per family", () => {
    expect(effectiveSkills(rows).map((s) => `${s.slug}@${s.version}`)).toEqual(["lake-recipes@1", "mine@2"]);
  });
  test("the list shows toggles, scope badges, and edit/deprecate only for editable scopes", () => {
    const html = renderToStaticMarkup(<SkillList skills={effectiveSkills(rows)} enabledIds={["c1"]} busy={false} onToggle={noop} onEdit={noop} onDeprecate={noop} onFork={noop} />);
    expect(html).toMatch(/aria-label="Enable Lake recipes"[^>]*checked/);
    expect(html).not.toMatch(/aria-label="Enable Mine"[^>]*checked/);
    expect(html).toContain("catalog · v1");
    // read-only catalog skill: no Edit, but a labeled Fork; the user's own skill: labeled Edit + Deprecate
    expect(html).not.toContain('aria-label="Edit Lake recipes"');
    expect(html).toContain('aria-label="Fork Lake recipes"');
    expect(html).toContain('aria-label="Edit Mine"');
    expect(html).toContain('aria-label="Deprecate Mine"');
    expect(html).not.toContain('aria-label="Fork Mine"');
    expect(html).toContain("</svg> Edit</button>");
    expect(forkSkillSlug("lake-recipes")).toBe("lake-recipes-copy");
    expect(html).toContain("scripts/lake_hello.sh");
  });
  test("validateSkillDraft mirrors the bundle rules", () => {
    expect(validateSkillDraft({ slug: "ok", files: { "SKILL.md": "---\nname: x\ndescription: d\n---\nbody\n", "scripts/a.sh": "echo" } })).toEqual({});
    const e = validateSkillDraft({ slug: "Bad", files: { "SKILL.md": "---\nname: x\n---\nbody", "../x": "y" } });
    expect(e.slug).toBeDefined(); expect(e["SKILL.md"]).toContain("description"); expect(e["../x"]).toBeDefined();
    expect(validateSkillDraft({ slug: "ok", files: {} })["SKILL.md"]).toContain("required");
    // Anthropic's layout is accepted client-side too; hidden entries and deep nesting are not
    const anth = validateSkillDraft({ slug: "ok", files: { "SKILL.md": "---\nname: x\ndescription: d\n---\nbody\n", "LICENSE.txt": "a", "references/schemas.md": "#", "scripts/__init__.py": "" } });
    expect(anth).toEqual({});
    const deep = validateSkillDraft({ slug: "ok", files: { "SKILL.md": "---\nname: x\ndescription: d\n---\nbody\n", ".git/x": "y", "a/b/c/d/e/f/g": "y" } });
    expect(deep[".git/x"]).toBeDefined(); expect(deep["a/b/c/d/e/f/g"]).toBeDefined();
  });
  test("the editor renders file rows with inline errors and disables Create while invalid", () => {
    const html = renderToStaticMarkup(<SkillEditor draft={{ slug: "", files: { "SKILL.md": "", "scripts/go.sh": "#!/bin/sh" } }} slugLocked={false} busy={false} onChange={noop} onSave={noop} onCancel={noop} />);
    expect(html).toMatch(/data-error-for="slug"/);
    expect(html).toMatch(/data-error-for="SKILL.md"[^>]*>SKILL.md is required/);
    expect(html).toContain('data-path="scripts/go.sh"');
    expect(html).toMatch(/<button[^>]*disabled[^>]*data-testid="save-skill"/);
  });
});

describe("MCP connections (D7)", () => {
  const reg = { id: "r1", scope: "workspace" as const, owner_ref: "acme", workspace_ref: "acme", name: "notes", url: "https://n.example.com/mcp", auth_kind: "oauth" as const, tools_hash: "h", tool_count: 3,
    connection: { id: "c1", registration_id: "r1", status: "connected" as const, has_access_token: true, has_refresh_token: true, has_api_key: false, scopes: ["read"], expires_at: null, consented_tools_hash: "h", exposed_tools: ["echo_read"] } };
  const noop = () => undefined;

  test("list shows the enable box, badge and actions per registration", () => {
    const html = renderToStaticMarkup(<ConnectionList registrations={[reg, { ...reg, id: "r2", name: "keyed", auth_kind: "api_key", connection: null }]} enabledIds={["c1"]} busy={false}
      canManage={() => true} onConnect={noop} onToggle={noop} onRecheck={noop} onRevoke={noop} onDelete={noop} onReview={noop} />);
    expect(html).toContain('aria-label="Enable notes"'); expect(html).toContain("checked");
    expect(html).toContain("connected · 1 tool exposed · 3 tools offered");
    expect(html).toContain('aria-label="Connect keyed"'); expect(html).toContain('aria-label="Disconnect notes"');
    expect(html).toMatch(/data-name="keyed"[^>]*data-status="none"/);
  });

  test("consent panel pre-selects read-only tools and flags changed ones", () => {
    const consent = { tools_hash: "h2", default_exposed: ["echo_read"], changed: ["echo_read"], added: [], removed: [],
      tools: [{ name: "echo_read", description: "Echo", risk: { readOnly: true, destructive: false, openWorld: false, hintsPresent: true }, annotations: {}, exposed: false, changed: true, added: false },
              { name: "write_note", description: "Write", risk: { readOnly: false, destructive: true, openWorld: false, hintsPresent: true }, annotations: {}, exposed: false, changed: false, added: false }] };
    const html = renderToStaticMarkup(<ConsentPanel serverName="notes" consent={consent} busy={false} onAllow={noop} onCancel={noop} />);
    expect(html).toMatch(/aria-label="Expose echo_read"[^>]*checked/);
    expect(html).not.toMatch(/aria-label="Expose write_note"[^>]*checked/);
    expect(html).toContain("1 tool changed upstream"); expect(html).toContain("read-only"); expect(html).toContain("destructive");
  });
});

describe("default-on skills", () => {
  const creator = { id: "sc2", scope: "catalog" as const, slug: "skill-creator", version: 2, name: "skill-creator", description: "d",
                    frontmatter: { default_enabled: true }, bundle_ref: "r", source: "seed", created_at: "2026-10-01T00:00:00Z", family_ids: ["sc1", "sc2"] };
  const plain = { ...creator, id: "l1", slug: "lake-recipes", name: "Lake recipes", frontmatter: {}, family_ids: ["l1"] };
  test("a default-on skill is enabled until any version of it is in the disabled list; others need an explicit enable", () => {
    expect(isSkillEnabled(creator, [], [])).toBe(true);
    expect(isSkillEnabled(creator, [], ["sc1"])).toBe(false);
    expect(isSkillEnabled(creator, ["sc2"], ["sc1"])).toBe(true);
    expect(isSkillEnabled(plain, [], [])).toBe(false);
    expect(toggleDisabledSkillIds([], creator, false)).toEqual(["sc2"]);
    expect(toggleDisabledSkillIds(["sc1", "l1"], creator, true)).toEqual(["l1"]);
  });
  test("the list shows the default-on badge and the checked box without any user choice", () => {
    const html = renderToStaticMarkup(<SkillList skills={[creator, plain]} enabledIds={[]} disabledIds={[]} busy={false} onToggle={noop} onEdit={noop} onDeprecate={noop} onFork={noop} />);
    expect(html).toMatch(/aria-label="Enable skill-creator"[^>]*checked/);
    expect(html).not.toMatch(/aria-label="Enable Lake recipes"[^>]*checked/);
    expect(html).toContain('data-testid="default-on"');
    expect(html).toContain('aria-label="Fork skill-creator"');
  });
});

describe("SkillViewer", () => {
  const skill = { id: "sc", scope: "catalog" as const, slug: "skill-creator", version: 1, name: "skill-creator", description: "Create skills",
                  frontmatter: { default_enabled: true }, bundle_ref: "r", source: "seed", created_at: "2026-10-01T00:00:00Z" };
  const files = { "scripts/run_eval.py": "print(1)", "SKILL.md": "---\nname: skill-creator\ndescription: d\n---\n# Skill Creator\n\nBody text", "LICENSE.txt": "Apache", "references/schemas.md": "# Schemas" };
  test("lists every bundled file with SKILL.md first and renders its markdown by default", () => {
    expect(orderSkillFiles(files)).toEqual(["SKILL.md", "LICENSE.txt", "references/schemas.md", "scripts/run_eval.py"]);
    const html = renderToStaticMarkup(<SkillViewer skill={skill} files={files} onClose={noop} onFork={noop} />);
    for (const p of Object.keys(files)) expect(html).toContain(p);
    expect(html).toContain('data-testid="skill-rendered"');
    expect(html).toContain("Skill Creator");
    // the YAML block is metadata, not prose
    expect(html).toContain('data-testid="skill-frontmatter"');
    expect(html).toMatch(/skill-frontmatter[^>]*>name: skill-creator/);
    expect(splitFrontmatter("plain")).toEqual({ frontmatter: null, body: "plain" });
    expect(splitFrontmatter("---\na: 1\n---\nbody")).toEqual({ frontmatter: "a: 1", body: "body" });
    expect(html).toContain("4 files");
    expect(html).toContain("</svg> Fork</button>");
    expect(html).not.toContain("</svg> Edit</button>");
    expect(html).toContain("default on");
  });
  test("the list offers View on every skill", () => {
    const html = renderToStaticMarkup(<SkillList skills={[skill]} enabledIds={[]} busy={false} onToggle={noop} onEdit={noop} onDeprecate={noop} onView={noop} />);
    expect(html).toContain('aria-label="View skill-creator"');
    const mine = renderToStaticMarkup(<SkillList skills={[{ ...skill, id: "p1", scope: "personal", slug: "profile-table", name: "Profile table", source: "agent", frontmatter: {} }]} enabledIds={[]} busy={false} onToggle={noop} onEdit={noop} onDeprecate={noop} />);
    expect(mine).toContain('data-testid="by-agent"');
  });
});
