"use client";

import { useMemo, useRef, useState } from "react";
import { Bot, GitBranch, Loader2, MoonStar, Send, Square } from "lucide-react";
import {
  AssistantRuntimeProvider, ComposerPrimitive, MessagePrimitive, ThreadPrimitive, useAuiState, useLocalRuntime,
  type ThreadMessageLike,
} from "@assistant-ui/react";
import { makeApprovalCard, type ApprovalResponder } from "@/components/agents/approval-card";
import { SteerBox } from "@/components/agents/steer-box";
import { ToolCard } from "@/components/agents/tool-card";
import { authedBffFetch } from "@/lib/session";
import { createCatalystAdapter, type TurnMeta } from "@/lib/thread-adapter";
import { APPROVAL_TOOL, ARTIFACT_PART } from "@/lib/thread-model";
import type { Entry, RecordMessage } from "@/lib/turn-reducer";
import { Paperclip } from "lucide-react";
import type { ToolCallMessagePartProps } from "@assistant-ui/react";

export interface AgentThreadProps {
  /** BFF path of the session's turn relay. */
  turnPath: string;
  initialMessages: ThreadMessageLike[];
  agentStatus: string | undefined;
  pollSession: () => Promise<RecordMessage[]>;
  respondApproval: ApprovalResponder;
  steer: (message: string) => Promise<void>;
  onTurnEnd?: () => void;
  /** A new artifact arrived (live or resumed): the page adds it to the panel. */
  onArtifact?: (artifact: Extract<Entry, { kind: "artifact" }>) => void;
  /** The user clicked an artifact chip in the thread. */
  onOpenArtifact?: (messageId: string) => void;
  /** Fork the session from a user message (its record id): a child session opens with history up to there. */
  onFork?: (messageId: string) => void;
}

const IDLE_META: TurnMeta = { running: false, waking: false, turnId: null, lastTurn: null, thinkingChars: 0 };

function makeUserMessage(onFork: React.MutableRefObject<((messageId: string) => void) | undefined>) {
  return function UserMessage() {
    const id = useAuiState((s) => (s as { message?: { id?: string } }).message?.id);
    const isRecordId = typeof id === "string" && /^[0-9a-f-]{32,36}$/i.test(id); // record rows only; a just-sent message has no row yet
    return (
      <MessagePrimitive.Root className="group ml-auto flex max-w-[80%] items-start gap-1" data-role="user" data-message-id={id}>
        <div className="rounded-lg bg-primary/10 px-3 py-2 text-sm whitespace-pre-wrap"><MessagePrimitive.Parts /></div>
        {isRecordId && onFork.current && (
          <button type="button" onClick={() => onFork.current?.(id)} aria-label="Fork from here" title="Fork the conversation from this message"
            className="mt-1 rounded p-1 text-muted-foreground opacity-0 transition-opacity hover:bg-secondary hover:text-foreground group-hover:opacity-100 focus:opacity-100">
            <GitBranch className="h-3.5 w-3.5" />
          </button>
        )}
      </MessagePrimitive.Root>
    );
  };
}

function Text({ text }: { text: string }) {
  return <p className="whitespace-pre-wrap">{text}</p>;
}

function UsageFooter() {
  const custom = useAuiState((s) => (s as { message?: { metadata?: { custom?: Record<string, unknown> } } }).message?.metadata?.custom);
  const status = useAuiState((s) => (s as { message?: { status?: { type: string; reason?: string; error?: unknown } } }).message?.status);
  const usage = custom?.usage as { tokens_in?: number; tokens_out?: number } | undefined;
  if (!status || status.type === "running") return null;
  return (
    <p className="mt-1 text-[11px] text-muted-foreground" data-role="turn">
      turn {status.type === "complete" ? "completed" : status.reason ?? status.type}
      {typeof usage?.tokens_in === "number" ? ` · ${usage.tokens_in}→${usage.tokens_out ?? 0} tokens` : ""}
      {status.type === "incomplete" && status.error ? ` · ${String(status.error)}` : ""}
    </p>
  );
}

export function AgentThread(p: AgentThreadProps) {
  const [meta, setMeta] = useState<TurnMeta>(IDLE_META);
  const onTurnEnd = useRef(p.onTurnEnd);
  onTurnEnd.current = p.onTurnEnd;
  const pollSession = useRef(p.pollSession);
  pollSession.current = p.pollSession;
  const onArtifact = useRef(p.onArtifact);
  onArtifact.current = p.onArtifact;
  const onOpenArtifact = useRef(p.onOpenArtifact);
  onOpenArtifact.current = p.onOpenArtifact;
  const onFork = useRef(p.onFork);
  onFork.current = p.onFork;
  const UserMessage = useMemo(() => makeUserMessage(onFork), []);

  const adapter = useMemo(() => createCatalystAdapter({
    path: p.turnPath,
    fetcher: authedBffFetch,
    pollSession: () => pollSession.current(),
    onArtifact: (a) => onArtifact.current?.(a),
    onMeta: (m) => {
      setMeta(m);
      if (!m.running && m.lastTurn) onTurnEnd.current?.();
    },
  }), [p.turnPath]);
  const runtime = useLocalRuntime(adapter, { initialMessages: p.initialMessages, maxSteps: 1 });
  const ApprovalCard = useMemo(() => makeApprovalCard(p.respondApproval), [p.respondApproval]);

  const ArtifactChip = useMemo(() => function ArtifactChip({ args }: ToolCallMessagePartProps<{ message_id: string; kind: string; title: string; bytes: number }>) {
    return (
      <button type="button" onClick={() => onOpenArtifact.current?.(args.message_id)} data-role="artifact-chip" data-message-id={args.message_id}
        className="my-1 inline-flex items-center gap-1.5 rounded-md border border-primary/40 bg-primary/5 px-2 py-1 text-xs hover:bg-primary/10">
        <Paperclip className="h-3.5 w-3.5 text-primary" /> <span className="font-medium">{args.title}</span>
        <span className="text-muted-foreground">{args.kind} · {args.bytes} bytes · open in panel</span>
      </button>
    );
  }, []);

  const AssistantMessage = useMemo(() => function AssistantMessage() {
    return (
      <MessagePrimitive.Root className="max-w-[92%] rounded-lg border bg-card px-3 py-2 text-sm" data-role="assistant">
        <MessagePrimitive.Parts components={{ Text, tools: { by_name: { [APPROVAL_TOOL]: ApprovalCard, [ARTIFACT_PART]: ArtifactChip }, Fallback: ToolCard } }} />
        <UsageFooter />
      </MessagePrimitive.Root>
    );
  }, [ApprovalCard, ArtifactChip]);

  const hibernated = p.agentStatus === "stopped" && !meta.running;

  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <ThreadPrimitive.Root className="flex h-full flex-col" data-testid="session-view">
        {meta.waking && (
          <div className="mb-3 flex items-center gap-2 rounded-md border border-status-info/40 bg-card px-3 py-2 text-sm" data-testid="waking">
            <Loader2 className="h-4 w-4 animate-spin text-status-info" /> Waking your agent… (hibernated pods resume with their history)
          </div>
        )}
        {hibernated && !meta.waking && (
          <div className="mb-3 flex items-center gap-2 rounded-md border bg-card px-3 py-2 text-xs text-muted-foreground" data-testid="hibernated">
            <MoonStar className="h-3.5 w-3.5" /> Your agent is hibernated. Sending a message wakes it.
          </div>
        )}
        <ThreadPrimitive.Viewport className="flex flex-1 flex-col gap-3 overflow-y-auto pr-1">
          <ThreadPrimitive.Empty>
            <div className="flex flex-col items-center py-12 text-center text-muted-foreground">
              <Bot className="h-10 w-10" />
              <p className="mt-3 text-sm">Say hello — this session is empty.</p>
            </div>
          </ThreadPrimitive.Empty>
          <ThreadPrimitive.Messages components={{ UserMessage, AssistantMessage }} />
          {meta.running && !meta.waking && (
            <p className="flex items-center gap-1.5 text-xs text-muted-foreground" data-testid="running">
              <Loader2 className="h-3.5 w-3.5 animate-spin" /> thinking{meta.thinkingChars > 0 ? ` (${meta.thinkingChars} chars)` : ""}…
            </p>
          )}
          <ThreadPrimitive.ViewportFooter className="sticky bottom-0 mt-auto bg-background pt-2">
            <ComposerPrimitive.Root className="flex items-end gap-2 rounded-lg border bg-card p-2">
              <ComposerPrimitive.Input
                aria-label="Message"
                placeholder={meta.running ? "Your agent is working… (steer below)" : "Message your agent"}
                className="min-h-[2.5rem] max-h-40 w-full resize-none bg-transparent text-sm outline-none"
                submitOnEnter
              />
              <ThreadPrimitive.If running={false}>
                <ComposerPrimitive.Send className="inline-flex h-9 items-center gap-1 rounded-md bg-primary px-3 text-sm font-medium text-primary-foreground disabled:opacity-50">
                  <Send className="h-4 w-4" /> Send
                </ComposerPrimitive.Send>
              </ThreadPrimitive.If>
              <ThreadPrimitive.If running>
                <ComposerPrimitive.Cancel className="inline-flex h-9 items-center gap-1 rounded-md border px-3 text-sm font-medium">
                  <Square className="h-4 w-4" /> Stop
                </ComposerPrimitive.Cancel>
              </ThreadPrimitive.If>
            </ComposerPrimitive.Root>
            {meta.running && <SteerBox onSteer={p.steer} />}
            {meta.lastTurn && !meta.running && (
              <p className="mt-1 text-[11px] text-muted-foreground" data-testid="usage-footer">
                last turn {meta.lastTurn.status}
                {typeof meta.lastTurn.usage?.tokens_in === "number" ? ` · ${meta.lastTurn.usage.tokens_in}→${meta.lastTurn.usage.tokens_out ?? 0} tokens` : ""}
                {meta.lastTurn.error ? ` · ${meta.lastTurn.error}` : ""}
              </p>
            )}
          </ThreadPrimitive.ViewportFooter>
        </ThreadPrimitive.Viewport>
      </ThreadPrimitive.Root>
    </AssistantRuntimeProvider>
  );
}
