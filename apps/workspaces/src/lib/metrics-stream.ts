"use client";

/**
 * SSE-over-fetch client for the BFF's streaming endpoints (metrics + logs).
 *
 * The browser cannot set an Authorization header on native EventSource, and the
 * BFF authenticates with a Bearer JWT — so we consume the text/event-stream via
 * fetch() + a ReadableStream reader and parse frames by hand. The browser only
 * ever calls /bff; it never talks to Prometheus or Kubernetes directly.
 */

import { BFF_BASE, getFreshToken } from "./session";

export type MetricFrame = Record<string, unknown>;

export interface SseCallbacks {
  /** Every parsed frame: `event` is the SSE event name ("message" default). */
  onEvent: (event: string, data: Record<string, unknown>) => void;
  onError?: (message: string) => void;
}

/**
 * Open an SSE stream and reconnect with capped exponential backoff until the
 * returned stop() is called. `path` may be a function so callers can vary the
 * query string between attempts (e.g. shrink `tail` after the first connect).
 */
/**
 * Every healthy stream carries bytes at least every ~15s (data ticks or
 * `: keepalive` comments). A connection silent for longer than this is stalled
 * — 200 headers but no body has been seen in the wild — and is aborted so the
 * reconnect loop can recover, instead of hanging the consumer forever.
 */
const STALL_TIMEOUT_MS = 35000;

export function streamSse(
  path: string | (() => string),
  { onEvent, onError }: SseCallbacks,
): () => void {
  const controller = new AbortController();
  let backoff = 1000; // ms; grows to a cap, resets after a clean frame

  const connectOnce = async (): Promise<void> => {
    // Per-attempt controller so the stall watchdog can abort one connection
    // without tearing down the whole stream.
    const attempt = new AbortController();
    const onOuterAbort = () => attempt.abort();
    controller.signal.addEventListener("abort", onOuterAbort);
    let stallTimer = setTimeout(() => attempt.abort(), STALL_TIMEOUT_MS);
    const resetStall = () => {
      clearTimeout(stallTimer);
      stallTimer = setTimeout(() => attempt.abort(), STALL_TIMEOUT_MS);
    };
    try {
      const target = typeof path === "function" ? path() : path;
      const resp = await fetch(`${BFF_BASE}${target}`, {
        headers: { Authorization: `Bearer ${(await getFreshToken()) ?? ""}` },
        signal: attempt.signal,
      });
      if (!resp.ok || !resp.body) {
        onError?.(`stream failed (${resp.status})`);
        return;
      }
      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        resetStall();
        buffer += decoder.decode(value, { stream: true });
        // SSE frames are separated by a blank line.
        let idx: number;
        while ((idx = buffer.indexOf("\n\n")) !== -1) {
          const raw = buffer.slice(0, idx);
          buffer = buffer.slice(idx + 2);
          let event = "message";
          for (const line of raw.split("\n")) {
            if (line.startsWith("event:")) event = line.slice(6).trim();
            else if (line.startsWith("data:")) {
              try {
                onEvent(event, JSON.parse(line.slice(5).trim()));
                backoff = 1000; // healthy frame → reset backoff
              } catch {
                /* ignore malformed frame */
              }
            }
          }
        }
      }
    } finally {
      clearTimeout(stallTimer);
      controller.signal.removeEventListener("abort", onOuterAbort);
    }
  };

  (async () => {
    // Reconnect until the caller aborts, so a transient drop or a stalled
    // connection never freezes the consumer until it remounts.
    while (!controller.signal.aborted) {
      try {
        await connectOnce();
      } catch (e) {
        // A watchdog abort is a retry, not a shutdown — only the caller's
        // own abort ends the loop.
        if (controller.signal.aborted) return;
        if ((e as Error).name !== "AbortError") onError?.((e as Error).message);
      }
      if (controller.signal.aborted) return;
      await new Promise((r) => setTimeout(r, backoff));
      backoff = Math.min(backoff * 2, 15000);
    }
  })();

  return () => controller.abort();
}

/**
 * Open a metrics SSE stream. Calls `onFrame` for each JSON `data:` frame
 * regardless of event name — the historical behavior every metrics consumer
 * was written against.
 */
export function streamMetric(
  path: string,
  onFrame: (frame: MetricFrame) => void,
  onError?: (message: string) => void,
): () => void {
  return streamSse(path, { onEvent: (_event, data) => onFrame(data), onError });
}
