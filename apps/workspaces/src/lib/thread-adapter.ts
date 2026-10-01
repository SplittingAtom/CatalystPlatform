/**
 * assistant-ui `ChatModelAdapter` over the Catalyst turn stream (spec
 * fc2ee8af D3/D10).
 *
 * One `run` = one turn: the last user message is POSTed to the BFF SSE relay,
 * events are folded through the pure reducer and re-emitted as cumulative
 * assistant content. Approvals keep the stream open (the pod waits up to the
 * TTL) — the approval card answers `POST /responses` out of band and the
 * stream simply continues. If the *transport* drops mid-turn the adapter
 * resumes from the record: it follows the turn by id (polling GET session)
 * until the `turn.end` row lands, keeps what was already streamed while the
 * record is unreachable, honours Stop/unmount, and never duplicates (ac-3).
 */

import type { ChatModelAdapter, ChatModelRunOptions, ChatModelRunResult } from "@assistant-ui/react";
import { entriesToParts } from "./thread-model";
import { applyTurnEvent, historyToEntries, initialTurnState, type Entry, type RecordMessage, type TurnState, type TurnSummary } from "./turn-reducer";
import { runTurn, type Fetcher, type TurnOutcome } from "./turn-stream";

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
  /** Every artifact the turn produced (live event, or found in the record while resuming). */
  onArtifact?: (artifact: Extract<Entry, { kind: "artifact" }>) => void;
  pollIntervalMs?: number;
  pollTimeoutMs?: number;
  /** Consecutive record failures tolerated while resuming before the turn is reported as lost. */
  maxPollFailures?: number;
}

type Item = { event: string; data: Record<string, unknown> } | { done: TurnOutcome };

const DEFAULT_POLL_MS = 2000;
const DEFAULT_POLL_TIMEOUT_MS = 35 * 60 * 1000; // past the compute run budget
const DEFAULT_MAX_POLL_FAILURES = 5;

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

/** Sleep that returns early when the signal fires. */
function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    if (signal.aborted) return resolve();
    const timer = setTimeout(done, ms);
    function done() { clearTimeout(timer); signal.removeEventListener("abort", done); resolve(); }
    signal.addEventListener("abort", done, { once: true });
  });
}

/** The turn to follow when the stream died before `turn.started`: the latest user row's. */
function lastUserTurnId(rows: readonly RecordMessage[]): string | null {
  const last = [...rows].reverse().find((r) => r.role === "user" && r.turn_id);
  return last?.turn_id ?? null;
}

const sameEntries = (a: readonly Entry[], b: readonly Entry[]): boolean => JSON.stringify(a) === JSON.stringify(b);

export function createCatalystAdapter(opts: AdapterOptions): ChatModelAdapter {
  const pollMs = opts.pollIntervalMs ?? DEFAULT_POLL_MS;
  const pollTimeout = opts.pollTimeoutMs ?? DEFAULT_POLL_TIMEOUT_MS;
  const maxFailures = opts.maxPollFailures ?? DEFAULT_MAX_POLL_FAILURES;

  async function* resumeFromRecord(start: TurnState, signal: AbortSignal): AsyncGenerator<ChatModelRunResult, void> {
    let state: TurnState = { ...start, waking: false, running: true };
    const startedAt = Date.now();
    let failures = 0;
    let lastYielded: readonly Entry[] | null = null;
    const finish = (s: TurnState, summary: TurnSummary) => {
      const done: TurnState = { ...s, running: false, lastTurn: summary };
      opts.onMeta(meta(done));
      return result(done, finalStatus(summary));
    };
    for (;;) {
      if (signal.aborted) { yield finish(state, { status: "cancelled" }); return; }
      let rows: RecordMessage[] | null = null;
      let failure: string | null = null;
      try {
        rows = await opts.pollSession();
        failures = 0;
      } catch (e) {
        failures += 1;
        failure = e instanceof Error ? e.message : String(e);
      }
      if (signal.aborted) { yield finish(state, { status: "cancelled" }); return; }
      if (rows === null) {
        if (failures >= maxFailures) {
          yield finish(state, { status: "error", error: `lost the live stream and could not read the record: ${failure}` });
          return;
        }
      } else {
        const turnId = state.turnId ?? lastUserTurnId(rows);
        const mine = turnId ? rows.filter((r) => r.turn_id === turnId && r.role !== "user") : [];
        const entries = historyToEntries(mine);
        const end = entries.find((e): e is Extract<Entry, { kind: "turn" }> => e.kind === "turn");
        const known = new Set(state.entries.filter((e) => e.kind === "artifact").map((e) => e.id));
        for (const e of entries) if (e.kind === "artifact" && !known.has(e.id)) opts.onArtifact?.(e);
        state = { ...state, turnId, entries: entries.length > 0 ? entries : state.entries };
        if (end) {
          yield finish(state, { status: end.status, usage: end.usage, error: end.error });
          return;
        }
        if (lastYielded === null || !sameEntries(lastYielded, state.entries)) {
          lastYielded = state.entries;
          opts.onMeta(meta(state));
          yield result(state, { type: "running" });
        }
      }
      if (Date.now() - startedAt > pollTimeout) {
        yield finish(state, { status: "error", error: "lost the live stream and the record never closed the turn" });
        return;
      }
      await sleep(pollMs, signal);
    }
  }

  return {
    async *run(options: ChatModelRunOptions): AsyncGenerator<ChatModelRunResult, void> {
      const message = lastUserText(options);
      const signal = options.abortSignal;
      let state = initialTurnState();
      const q = queue<Item>();
      void runTurn({
        fetcher: opts.fetcher, path: opts.path, message, signal,
        onEvent: (event, data) => q.push({ event, data }),
      }).then((summary) => q.push({ done: summary }));

      for (;;) {
        const item = await q.next();
        if ("done" in item) {
          // the stream ended without turn.end/error being folded (e.g. cancelled before the first byte)
          state = { ...state, running: false, waking: false, lastTurn: state.lastTurn ?? item.done };
          opts.onMeta(meta(state));
          yield result(state, finalStatus(item.done));
          return;
        }
        if (item.event === "error" && item.data.transport === true) {
          if (signal.aborted) {
            state = { ...state, running: false, waking: false, lastTurn: { status: "cancelled" } };
            opts.onMeta(meta(state));
            yield result(state, finalStatus(state.lastTurn as TurnSummary));
            return;
          }
          yield* resumeFromRecord(state, signal); // the turn is still alive on the pod
          return;
        }
        state = applyTurnEvent(state, item.event, item.data);
        opts.onMeta(meta(state));
        if (item.event === "artifact") {
          const made = state.entries[state.entries.length - 1];
          if (made?.kind === "artifact") opts.onArtifact?.(made);
        }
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
    },
  };
}
