"use client";

import { Bot } from "lucide-react";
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
      <EmptyState
        icon={<Bot />}
        title={agent ? "Pick a session or start a new one" : "Select a workspace to meet your agent"}
        description="Sessions are kept in the platform record; your agent pod only wakes when you send a message."
      />
    );
  }
  return <p className="text-sm text-muted-foreground" data-testid="session-view">{loading ? "Loading session…" : "Preparing the thread…"}</p>;
}
