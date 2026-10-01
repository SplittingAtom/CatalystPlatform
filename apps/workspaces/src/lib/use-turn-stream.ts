"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { authedBffFetch } from "./session";
import { applyTurnEvent, initialTurnState, type Entry, type TurnState } from "./turn-reducer";
import { runTurn } from "./turn-stream";

/**
 * Session transcript state + `send()` for one open session. Live events are
 * folded through the pure reducer; `reset()` seeds the transcript from the
 * record when a session is opened. Unmount aborts an in-flight stream (the
 * compute relay then releases the turn claim).
 */
export function useTurnStream(path: string | null) {
  const [state, setState] = useState<TurnState>(() => initialTurnState());
  const abort = useRef<AbortController | null>(null);

  useEffect(() => () => abort.current?.abort(), []);

  const reset = useCallback((entries: Entry[]) => {
    abort.current?.abort();
    abort.current = null;
    setState(initialTurnState(entries));
  }, []);

  const send = useCallback(
    async (message: string) => {
      if (!path) return;
      const controller = new AbortController();
      abort.current = controller;
      const id = `u-${Date.now()}`;
      setState((prev) => ({ ...prev, running: true, lastTurn: null, entries: [...prev.entries, { kind: "user", id, text: message }] }));
      const summary = await runTurn({
        fetcher: authedBffFetch,
        path,
        message,
        signal: controller.signal,
        onEvent: (event, data) => {
          if (controller.signal.aborted) return;
          setState((prev) => applyTurnEvent(prev, event, data));
        },
      });
      if (abort.current === controller) abort.current = null;
      return summary;
    },
    [path],
  );

  return { state, send, reset, running: state.running };
}
