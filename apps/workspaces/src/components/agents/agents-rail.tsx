"use client";

import { Bot, Brain, MessageSquarePlus, Pencil, Play, Plug, Puzzle, Search, Settings as SettingsIcon, Sparkles } from "lucide-react";
import { StatusDot } from "@catalyst/ui";
import { RailSection } from "@/components/left-rail";
import { agentPresence, definitionName, sessionLabel, type AgentDefinition, type AgentRuntime, type AgentSession } from "@/lib/agents";

export interface AgentsRailProps {
  workspaces: string[];
  workspaceRef: string | null;
  onWorkspace: (ref: string) => void;
  agent: AgentRuntime | null;
  agentStatus: string | undefined;
  definitions: AgentDefinition[];
  sessions: AgentSession[];
  selectedSessionId: string | null;
  onSelectSession: (id: string) => void;
  onNewSession: () => void;
  /** Start a session pinned to a definition (D5: the session keeps that version). */
  onUseDefinition?: (definition: AgentDefinition) => void;
  /** A workspace is selected, so a session can be started (the pod is created on demand). */
  canStart: boolean;
  query: string;
  onQuery: (q: string) => void;
  loading: boolean;
  error: string | null;
}

const SCOPE_LABEL: Record<AgentDefinition["scope"], string> = { personal: "mine", workspace: "shared", gallery: "gallery" };

/** Left rail of the Agents section: workspace switcher (selects the pod),
 * presence, the effective agent set and the session list — all read from
 * Postgres through the BFF, never from the pod (D4: browsing never wakes). */
export function AgentsRail(p: AgentsRailProps) {
  const presence = agentPresence(p.agentStatus);
  return (
    <>
      <RailSection title="Workspace">
        <select
          aria-label="Workspace"
          className="w-full rounded-md border bg-card px-2 py-1.5 text-sm"
          value={p.workspaceRef ?? ""}
          onChange={(e) => p.onWorkspace(e.target.value)}
        >
          {p.workspaceRef === null && <option value="">Select a workspace…</option>}
          {p.workspaces.map((w) => (
            <option key={w} value={w}>{w}</option>
          ))}
        </select>
        <div className="flex items-center gap-2 px-1 text-xs text-muted-foreground" data-testid="agent-presence">
          <StatusDot status={presence.dot} pulse={presence.pulse} label={`agent ${presence.label}`} />
          <span>
            {p.agent ? `your agent is ${presence.label}` : p.loading ? "looking for your agent…" : p.workspaceRef ? "no agent yet — start a session to create one" : "no workspace selected"}
          </span>
        </div>
      </RailSection>

      <RailSection
        title="Agents"
        icon={<Bot />}
        action={
          <span className="inline-flex gap-1">
            <a href="/agents/editor" className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs text-primary hover:bg-primary/10" title="Agent editor"><Pencil className="h-3.5 w-3.5" /> Edit</a>
            <a href="/agents/skills" className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs text-primary hover:bg-primary/10" title="Skills"><Puzzle className="h-3.5 w-3.5" /></a>
            <a href="/agents/connections" className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs text-primary hover:bg-primary/10" title="MCP connections"><Plug className="h-3.5 w-3.5" /></a>
            <a href="/agents/memory" className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs text-primary hover:bg-primary/10" title="Memory"><Brain className="h-3.5 w-3.5" /></a>
            <a href="/agents/settings" className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs text-primary hover:bg-primary/10" title="Agent settings"><SettingsIcon className="h-3.5 w-3.5" /></a>
          </span>
        }
      >
        {p.definitions.length === 0 ? (
          <p className="px-1 text-xs text-muted-foreground">{p.loading ? "Loading…" : "No agents yet — the gallery seeds Lake Analyst and Data Steward."}</p>
        ) : (
          <ul className="space-y-0.5">
            {p.definitions.map((d) => (
              <li key={d.id} className="group flex items-center gap-2 rounded-md px-2 py-1 text-sm" data-testid={`agent-${d.scope}`} data-slug={d.slug}>
                <Sparkles className="h-3.5 w-3.5 text-primary shrink-0" />
                <span className="truncate">{definitionName(d)}</span>
                <span className="ml-auto text-[10px] uppercase tracking-wider text-muted-foreground">{SCOPE_LABEL[d.scope]} · v{d.version}</span>
                {p.onUseDefinition && (
                  <button type="button" onClick={() => p.onUseDefinition?.(d)} disabled={!p.canStart} aria-label={`Use ${definitionName(d)}`} title="New session with this agent"
                    className="rounded p-0.5 text-primary opacity-60 hover:opacity-100 disabled:opacity-30"><Play className="h-3.5 w-3.5" /></button>
                )}
              </li>
            ))}
          </ul>
        )}
      </RailSection>

      <RailSection
        title="Sessions"
        action={
          <button
            type="button"
            onClick={p.onNewSession}
            disabled={!p.canStart}
            className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs text-primary hover:bg-primary/10 disabled:opacity-50"
            title="New session"
          >
            <MessageSquarePlus className="h-3.5 w-3.5" /> New
          </button>
        }
      >
        <label className="flex items-center gap-1.5 rounded-md border bg-card px-2 py-1">
          <Search className="h-3.5 w-3.5 text-muted-foreground" />
          <input
            aria-label="Search sessions"
            className="w-full bg-transparent text-sm outline-none"
            placeholder="Search sessions"
            value={p.query}
            onChange={(e) => p.onQuery(e.target.value)}
          />
        </label>
        {p.error && <p className="px-1 text-xs text-status-error">{p.error}</p>}
        {p.sessions.length === 0 ? (
          <p className="px-1 text-xs text-muted-foreground">
            {p.loading ? "Loading…" : p.query ? "No sessions match." : "No sessions yet. Start one — your agent wakes on the first message."}
          </p>
        ) : (
          <ul className="space-y-0.5" data-testid="session-list">
            {p.sessions.map((s) => (
              <li key={s.id}>
                <button
                  type="button"
                  onClick={() => p.onSelectSession(s.id)}
                  aria-current={p.selectedSessionId === s.id ? "true" : undefined}
                  className={`w-full truncate rounded-md px-2 py-1.5 text-left text-sm transition-colors ${
                    p.selectedSessionId === s.id ? "bg-primary/10 text-primary font-medium" : "text-muted-foreground hover:text-foreground hover:bg-secondary/60"
                  }`}
                >
                  {sessionLabel(s)}
                </button>
              </li>
            ))}
          </ul>
        )}
      </RailSection>
    </>
  );
}
