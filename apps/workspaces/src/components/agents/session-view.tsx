"use client";

import { Bot, Puzzle, Sparkles } from "lucide-react";
import { EmptyState } from "@catalyst/ui";
import type { AgentRuntime } from "@/lib/agents";

export interface SessionViewProps {
  agent: AgentRuntime | null;
  sessionId: string | null;
  loading: boolean;
}

/** Centre pane before a session's thread is ready: the empty state, or the
 * record loading. The conversation itself is `AgentThread` (assistant-ui). */
export function SessionView({ agent, sessionId, loading }: SessionViewProps) {
  if (!sessionId) {
    return (
      <div className="space-y-4">
        <EmptyState
          icon={<Bot />}
          title={agent ? "Pick a session or start a new one" : "Select a workspace to meet your agent"}
          description="Sessions are kept in the platform record; your agent pod only wakes when you send a message."
        />
        <div className="flex flex-wrap justify-center gap-2" data-testid="agents-quick-links">
          <a href="/agents/editor" className="inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm hover:bg-secondary/60"><Sparkles className="h-4 w-4 text-primary" /> Create or edit an agent</a>
          <a href="/agents/skills" className="inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm hover:bg-secondary/60"><Puzzle className="h-4 w-4 text-primary" /> Manage skills</a>
        </div>
      </div>
    );
  }
  return <p className="text-sm text-muted-foreground" data-testid="session-view">{loading ? "Loading session…" : "Preparing the thread…"}</p>;
}
