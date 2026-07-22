"use client";

/**
 * SSE-over-fetch client for the named-query metrics proxy.
 *
 * The browser cannot set an Authorization header on native EventSource, and the
 * BFF authenticates with a Bearer JWT — so we consume the text/event-stream via
 * fetch() + a ReadableStream reader and parse `data:` frames by hand. The
 * browser only ever calls /bff; it never talks to Prometheus.
 */

import { BFF_BASE, getSessionToken } from "./session";

export type MetricFrame = Record<string, unknown>;

/**
 * Open a metrics SSE stream. Calls `onFrame` for each JSON `data:` frame.
 * Returns a stop() function; also stops on the provided AbortSignal.
 */
export function streamMetric(
  path: string,
  onFrame: (frame: MetricFrame) => void,
  onError?: (message: string) => void,
): () => void {
  const controller = new AbortController();
  const token = getSessionToken();
  let backoff = 1000; // ms; grows to a cap, resets after a clean frame

  const connectOnce = async (): Promise<void> => {
    const resp = await fetch(`${BFF_BASE}${path}`, {
      headers: { Authorization: `Bearer ${token ?? ""}` },
      signal: controller.signal,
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
      buffer += decoder.decode(value, { stream: true });
      // SSE frames are separated by a blank line.
      let idx: number;
      while ((idx = buffer.indexOf("\n\n")) !== -1) {
        const raw = buffer.slice(0, idx);
        buffer = buffer.slice(idx + 2);
        for (const line of raw.split("\n")) {
          if (line.startsWith("data:")) {
            try {
              onFrame(JSON.parse(line.slice(5).trim()));
              backoff = 1000; // healthy frame → reset backoff
            } catch {
              /* ignore malformed frame */
            }
          }
        }
      }
    }
  };

  (async () => {
    // Reconnect with capped exponential backoff until the caller aborts, so a
    // transient drop no longer freezes the sparkline until the modal reopens.
    while (!controller.signal.aborted) {
      try {
        await connectOnce();
      } catch (e) {
        if ((e as Error).name === "AbortError") return;
        onError?.((e as Error).message);
      }
      if (controller.signal.aborted) return;
      await new Promise((r) => setTimeout(r, backoff));
      backoff = Math.min(backoff * 2, 15000);
    }
  })();

  return () => controller.abort();
}
