/**
 * assistant-ui `ChatModelAdapter` over the Catalyst turn stream (spec
 * fc2ee8af D3/D10).
 *
 * One `run` = one turn: the last user message is POSTed to the BFF SSE relay,
 * events are folded through the pure reducer and re-emitted as cumulative
 * assistant content. Approvals keep the stream open (the pod waits up to the
 * TTL) — the approval card answers `POST /responses` out of band and the
 * stream simply continues. If the stream drops mid-turn the adapter resumes
 * from the record: it polls the session by turn id until the `turn.end` row
 * lands, so nothing is duplicated and nothing is lost (ac-3).
 */

import type { ChatModelAdapter, ChatModelRunOptions, ChatModelRunResult } from "@assistant-ui/react";
import { entriesToParts } from "./thread-model";
import { applyTurnEvent, historyToEntries, initialTurnState, type RecordMessage, type TurnState, type TurnSummary } from "./turn-reducer";
import { runTurn, type Fetcher } from "./turn-stream";

export interface TurnMeta {
  running: boolean;
  waking: boolean;
  turnId: string | null;
  lastTurn: TurnSummary | null;
  thinkingChars: number;
}

export interface AdapterOptions {
  path: string;
  fetcher: Fetcher;
  /** All messages of the session from the record (used only after a dropped stream). */
  pollSession: () => Promise<RecordMessage[]>;
  onMeta: (meta: TurnMeta) => void;
  pollIntervalMs?: number;
  pollTimeoutMs?: number;
}

type Item = { event: string; data: Record<string, unknown> } | { done: TurnSummary };

const DEFAULT_POLL_MS = 2000;
const DEFAULT_POLL_TIMEOUT_MS = 35 * 60 * 1000; // past the compute run budget

function lastUserText(options: ChatModelRunOptions): string {
  const last = [...options.messages].reverse().find((m) => m.role === "user");
  if (!last) return "";
  return last.content.map((p) => (p.type === "text" ? p.text : "")).join("").trim();
}

const meta = (s: TurnState): TurnMeta => ({ running: s.running, waking: s.waking, turnId: s.turnId, lastTurn: s.lastTurn, thinkingChars: s.thinkingChars });

function result(s: TurnState, status: ChatModelRunResult["status"]): ChatModelRunResult {
  return {
    content: entriesToParts(s.entries),
    status,
    metadata: { custom: { ...(s.lastTurn?.usage ? { usage: s.lastTurn.usage } : {}), turn_id: s.turnId } },
  };
}

function finalStatus(summary: TurnSummary): ChatModelRunResult["status"] {
  if (summary.status === "completed") return { type: "complete", reason: "stop" };
  if (summary.status === "cancelled") return { type: "incomplete", reason: "cancelled" };
  return { type: "incomplete", reason: summary.status === "timeout" ? "length" : "error", error: summary.error ?? summary.status };
}

/** A tiny async queue so the callback-driven stream can feed the generator. */
function queue<T>() {
  const items: T[] = [];
  let wake: (() => void) | null = null;
  return {
    push(item: T) { items.push(item); wake?.(); wake = null; },
    async next(): Promise<T> {
      if (items.length === 0) await new Promise<void>((resolve) => { wake = resolve; });
      return items.shift() as T;
    },
  };
}

const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

export function createCatalystAdapter(opts: AdapterOptions): ChatModelAdapter {
  const pollMs = opts.pollIntervalMs ?? DEFAULT_POLL_MS;
  const pollTimeout = opts.pollTimeoutMs ?? DEFAULT_POLL_TIMEOUT_MS;

  async function* resumeFromRecord(state: TurnState): AsyncGenerator<ChatModelRunResult, void> {
    // The relay dropped but the pod keeps running and compute keeps recording:
    // follow this turn in the record until its turn.end row arrives.
    const turnId = state.turnId;
    const started = Date.now();
    for (;;) {
      let rows: RecordMessage[];
      try {
        rows = await opts.pollSession();
      } catch {
        rows = [];
      }
      const mine = turnId ? rows.filter((r) => r.turn_id === turnId && r.role !== "user") : [];
      const entries = historyToEntries(mine);
      const end = entries.find((e): e is Extract<typeof e, { kind: "turn" }> => e.kind === "turn");
      const snapshot: TurnState = { ...state, entries, running: !end, waking: false,
        lastTurn: end ? { status: end.status, usage: end.usage, error: end.error } : null };
      if (end) {
        opts.onMeta(meta(snapshot));
        yield result(snapshot, finalStatus(snapshot.lastTurn as TurnSummary));
        return;
      }
      yield result(snapshot, { type: "running" });
      if (Date.now() - started > pollTimeout) {
        const timedOut: TurnState = { ...snapshot, running: false, lastTurn: { status: "error", error: "lost the live stream and the record never closed the turn" } };
        opts.onMeta(meta(timedOut));
        yield result(timedOut, finalStatus(timedOut.lastTurn as TurnSummary));
        return;
      }
      await sleep(pollMs);
    }
  }

  return {
    async *run(options: ChatModelRunOptions): AsyncGenerator<ChatModelRunResult, void> {
      const message = lastUserText(options);
      let state = initialTurnState();
      const q = queue<Item>();
      void runTurn({
        fetcher: opts.fetcher, path: opts.path, message, signal: options.abortSignal,
        onEvent: (event, data) => q.push({ event, data }),
      }).then((summary) => q.push({ done: summary }));

      let dropped = false;
      for (;;) {
        const item = await q.next();
        if ("done" in item) {
          if (dropped) break;
          state = { ...state, running: false, lastTurn: state.lastTurn ?? item.done };
          opts.onMeta(meta(state));
          yield result(state, finalStatus(item.done));
          return;
        }
        if (item.event === "error" && /interrupted|ended before turn\.end|Failed to fetch|network/i.test(String(item.data.message ?? "")) && state.turnId) {
          dropped = true; // the turn is still alive on the pod; follow it in the record
          continue;
        }
        state = applyTurnEvent(state, item.event, item.data);
        opts.onMeta(meta(state));
        if (item.event === "turn.end") {
          yield result(state, finalStatus(state.lastTurn ?? { status: "completed" }));
          return;
        }
        if (item.event === "error") {
          yield result(state, finalStatus(state.lastTurn ?? { status: "error", error: String(item.data.message ?? "error") }));
          return;
        }
        yield result(state, { type: "running" });
      }
      yield* resumeFromRecord(state);
    },
  };
}
