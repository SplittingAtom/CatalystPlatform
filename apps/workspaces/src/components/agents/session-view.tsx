"use client";

import { useState } from "react";
import { Bot, Loader2, MoonStar, Send } from "lucide-react";
import { EmptyState } from "@catalyst/ui";
import { Transcript } from "@/components/agents/transcript";
import type { AgentRuntime } from "@/lib/agents";
import type { TurnState } from "@/lib/turn-reducer";

export interface SessionViewProps {
  agent: AgentRuntime | null;
  agentStatus: string | undefined;
  sessionId: string | null;
  state: TurnState;
  loading: boolean;
  onSend: (message: string) => void;
}

/** Centre pane: transcript + composer, with the wake/hibernated states made
 * visible (D10 "waking your agent"). */
export function SessionView({ agent, agentStatus, sessionId, state, loading, onSend }: SessionViewProps) {
  const [draft, setDraft] = useState("");
  const hibernated = agentStatus === "stopped" && !state.running;
  const busy = state.running || loading;
  const submit = () => {
    const text = draft.trim();
    if (!text || busy || !sessionId) return;
    setDraft("");
    onSend(text);
  };

  if (!sessionId) {
    return (
      <EmptyState
        icon={<Bot />}
        title={agent ? "Pick a session or start a new one" : "Select a workspace to meet your agent"}
        description="Sessions are kept in the platform record; your agent pod only wakes when you send a message."
      />
    );
  }

  return (
    <div className="flex h-full flex-col" data-testid="session-view">
      {state.waking && (
        <div className="mb-3 flex items-center gap-2 rounded-md border border-status-info/40 bg-card px-3 py-2 text-sm" data-testid="waking">
          <Loader2 className="h-4 w-4 animate-spin text-status-info" /> Waking your agent… (hibernated pods resume with their history)
        </div>
      )}
      {hibernated && !state.waking && (
        <div className="mb-3 flex items-center gap-2 rounded-md border bg-card px-3 py-2 text-xs text-muted-foreground" data-testid="hibernated">
          <MoonStar className="h-3.5 w-3.5" /> Your agent is hibernated. Sending a message wakes it.
        </div>
      )}
      <div className="flex-1 overflow-y-auto pr-1">
        {loading && state.entries.length === 0 ? (
          <p className="text-sm text-muted-foreground">Loading session…</p>
        ) : state.entries.length === 0 ? (
          <EmptyState icon={<Bot />} title="Say hello" description="This session is empty." />
        ) : (
          <Transcript entries={state.entries} />
        )}
        {state.running && !state.waking && (
          <p className="mt-2 flex items-center gap-1.5 text-xs text-muted-foreground" data-testid="running">
            <Loader2 className="h-3.5 w-3.5 animate-spin" /> thinking{state.thinkingChars > 0 ? ` (${state.thinkingChars} chars)` : ""}…
          </p>
        )}
      </div>
      <form
        className="mt-3 flex items-end gap-2 rounded-lg border bg-card p-2"
        onSubmit={(e) => { e.preventDefault(); submit(); }}
      >
        <textarea
          aria-label="Message"
          className="min-h-[2.5rem] max-h-40 w-full resize-y bg-transparent text-sm outline-none"
          placeholder={state.running ? "Your agent is working…" : loading ? "Loading session…" : "Message your agent"}
          value={draft}
          disabled={busy}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(); } }}
        />
        <button
          type="submit"
          disabled={busy || !draft.trim()}
          className="inline-flex h-9 items-center gap-1 rounded-md bg-primary px-3 text-sm font-medium text-primary-foreground disabled:opacity-50"
        >
          <Send className="h-4 w-4" /> Send
        </button>
      </form>
      {state.lastTurn && (
        <p className="mt-1 text-[11px] text-muted-foreground" data-testid="usage-footer">
          last turn {state.lastTurn.status}
          {typeof state.lastTurn.usage?.tokens_in === "number" ? ` · ${state.lastTurn.usage.tokens_in}→${state.lastTurn.usage.tokens_out ?? 0} tokens` : ""}
          {state.lastTurn.error ? ` · ${state.lastTurn.error}` : ""}
        </p>
      )}
    </div>
  );
}
