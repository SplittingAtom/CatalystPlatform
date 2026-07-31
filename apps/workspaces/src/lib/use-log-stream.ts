"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { detectLevel, splitK8sTimestamp, stripAnsi, type LogLevel } from "@catalyst/ui";
import { streamSse } from "./metrics-stream";

/** Ring-buffer cap — a long session must not grow the tab unboundedly. */
export const LOG_BUFFER_MAX = 5000;

export interface LogEntry {
  seq: number;
  /** Raw line (ANSI intact) for the styled renderer. */
  raw: string;
  /** ANSI-stripped text for filtering / copy / download. */
  plain: string;
  level?: LogLevel;
  /** RFC3339 prefix when the stream runs with timestamps=true. */
  ts?: string;
  /** Present on boundary rows instead of log text: the stream-end reason. */
  divider?: string;
}

export interface LogStreamState {
  entries: LogEntry[];
  /** True once the ring buffer has dropped old lines. */
  trimmed: boolean;
  error?: string;
}

interface Options {
  tail: number;
  timestamps: boolean;
  enabled: boolean;
}

/**
 * Live pod-log stream for one runtime (spec 18a40ef3): consumes the BFF's
 * /runtimes/{id}/logs/stream SSE, keeps a bounded ring buffer, and turns
 * terminal `end` events into divider entries so container restarts are
 * visible boundaries. Appends are coalesced per animation frame so a log
 * flood cannot freeze the tab. Closes while hidden, resumes on focus.
 */
export function useLogStream(id: string | null, { tail, timestamps, enabled }: Options): LogStreamState & { clear: () => void } {
  const [state, setState] = useState<LogStreamState>({ entries: [], trimmed: false });
  const entriesRef = useRef<LogEntry[]>([]);
  const pendingRef = useRef<LogEntry[]>([]);
  const rafRef = useRef<number | null>(null);
  const seqRef = useRef(0);
  const trimmedRef = useRef(false);
  // After a clean `end` (container stopped/restarted) the next connect re-tails
  // the NEW container; after a transient failure it reconnects with tail=0 so
  // lines already on screen are not duplicated.
  const nextTailRef = useRef(tail);

  const clear = useCallback(() => {
    entriesRef.current = [];
    pendingRef.current = [];
    trimmedRef.current = false;
    setState({ entries: [], trimmed: false });
  }, []);

  useEffect(() => {
    clear();
    nextTailRef.current = tail;
    if (!id || !enabled) return;

    const flush = () => {
      rafRef.current = null;
      if (pendingRef.current.length === 0) return;
      const merged = [...entriesRef.current, ...pendingRef.current];
      pendingRef.current = [];
      if (merged.length > LOG_BUFFER_MAX) trimmedRef.current = true;
      entriesRef.current = merged.slice(-LOG_BUFFER_MAX);
      setState({ entries: entriesRef.current, trimmed: trimmedRef.current });
    };

    const schedule = () => {
      if (rafRef.current == null) rafRef.current = requestAnimationFrame(flush);
    };

    const push = (entry: Omit<LogEntry, "seq">) => {
      pendingRef.current = [...pendingRef.current, { ...entry, seq: seqRef.current++ }];
      schedule();
    };

    const toEntry = (line: string): Omit<LogEntry, "seq"> => {
      const { ts, text } = timestamps ? splitK8sTimestamp(line) : { text: line };
      const plain = text.includes("\x1b") ? stripAnsi(text) : text;
      return { raw: text, plain, ts, level: detectLevel(plain) };
    };

    const onEvent = (event: string, data: Record<string, unknown>) => {
      if (event === "end") {
        push({ raw: "", plain: "", divider: String(data.reason ?? "stream_closed") });
        nextTailRef.current = tail;
        return;
      }
      const lines = data.lines;
      if (Array.isArray(lines)) {
        for (const line of lines) push(toEntry(String(line)));
        nextTailRef.current = 0; // healthy data → transient reconnects resume tail-free
      }
    };

    const onError = (message: string) =>
      setState((prev) => ({ ...prev, error: message }));

    let stop: (() => void) | null = null;
    const path = () =>
      `/runtimes/${id}/logs/stream?tail=${nextTailRef.current}&timestamps=${timestamps}`;
    const open = () => { if (!stop) stop = streamSse(path, { onEvent, onError }); };
    const close = () => { stop?.(); stop = null; };
    const onVisibility = () => (document.hidden ? close() : open());

    if (!document.hidden) open();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      close();
      document.removeEventListener("visibilitychange", onVisibility);
      if (rafRef.current != null) cancelAnimationFrame(rafRef.current);
    };
  }, [id, tail, timestamps, enabled, clear]);

  return { ...state, clear };
}
