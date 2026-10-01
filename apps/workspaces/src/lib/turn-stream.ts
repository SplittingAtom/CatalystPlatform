/**
 * One agent turn over the BFF SSE relay (spec fc2ee8af D3).
 *
 * `runTurn` is I/O-injected (a `fetcher` that already carries the bearer —
 * `authedBffFetch` in the app, a stub in tests) and never rejects: transport
 * failures, non-200 replies and streams that stop short all surface as a
 * synthetic `error` event plus an `{status: "error"}` summary, so a caller
 * folding events through `applyTurnEvent` always reaches a terminal state.
 */

import { createSseParser } from "./sse-parse";
import type { TurnSummary } from "./turn-reducer";

export type Fetcher = (path: string, init?: RequestInit) => Promise<Response>;

export interface RunTurnOptions {
  fetcher: Fetcher;
  path: string;
  message: string;
  onEvent: (event: string, data: Record<string, unknown>) => void;
  signal?: AbortSignal;
}

async function errorDetail(resp: Response): Promise<string> {
  try {
    const body = (await resp.json()) as { detail?: unknown };
    if (body && typeof body.detail === "string") return body.detail;
  } catch {
    /* non-JSON error body */
  }
  return `turn request failed (${resp.status})`;
}

/** `transport: true` marks failures of the relay itself (the turn may still be alive on the pod). */
export type TurnOutcome = TurnSummary & { transport?: true };

const isAbort = (e: unknown): boolean =>
  (e instanceof DOMException && e.name === "AbortError") || (e instanceof Error && e.name === "AbortError");

export async function runTurn({ fetcher, path, message, onEvent, signal }: RunTurnOptions): Promise<TurnOutcome> {
  const fail = (text: string, transport = false): TurnOutcome => {
    onEvent("error", transport ? { message: text, transport: true } : { message: text });
    return transport ? { status: "error", error: text, transport: true } : { status: "error", error: text };
  };
  const cancelled = (): TurnOutcome => ({ status: "cancelled" });

  let resp: Response;
  try {
    resp = await fetcher(path, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
      body: JSON.stringify({ message }),
      signal,
    });
  } catch (e) {
    if (signal?.aborted || isAbort(e)) return cancelled();
    return fail(e instanceof Error ? e.message : String(e), true);
  }
  if (resp.status !== 200) return fail(await errorDetail(resp));
  if (!resp.body) return fail("the turn stream had no body", true);

  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  const parser = createSseParser();
  let ended: TurnSummary | null = null;
  const handle = (ev: { event: string; data: Record<string, unknown> }) => {
        onEvent(ev.event, ev.data);
        if (ev.event === "turn.end") {
          const d = ev.data;
          ended = {
            status: typeof d.status === "string" ? d.status : "completed",
            usage: d.usage && typeof d.usage === "object" ? (d.usage as Record<string, unknown>) : undefined,
            error: typeof d.error === "string" ? d.error : undefined,
          };
        } else if (ev.event === "error" && !ended) {
          const message = ev.data.message;
          ended = { status: "error", error: typeof message === "string" ? message : "stream error" };
        }
  };
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      parser.feed(decoder.decode(value, { stream: true })).forEach(handle);
    }
    // a final partial UTF-8 sequence and an event without its trailing blank line
    parser.feed(decoder.decode()).forEach(handle);
    parser.end().forEach(handle);
  } catch (e) {
    if (ended) return ended;
    if (signal?.aborted || isAbort(e)) return cancelled();
    return fail(e instanceof Error ? e.message : String(e), true);
  }
  if (ended) return ended;
  if (signal?.aborted) return cancelled();
  return fail("the agent stream ended before turn.end (connection dropped?)", true);
}

