"use client";

import { useEffect, useRef } from "react";

/**
 * Interval polling that PAUSES while the tab is hidden — a background tab makes
 * zero requests — and fires immediately on mount and whenever the tab becomes
 * visible again (so the user always sees fresh data on return). The callback is
 * held in a ref so changing its identity between renders does not reset the
 * timer (only `intervalMs`/`enabled` do).
 *
 * Replaces the scattered `useEffect(() => { fn(); setInterval(fn, ms) })`
 * pollers, which kept firing in background tabs and multiplied per row.
 */
export function usePolling(fn: () => void, intervalMs: number, enabled = true): void {
  const saved = useRef(fn);
  saved.current = fn;

  useEffect(() => {
    if (!enabled) return;
    let id: ReturnType<typeof setInterval> | null = null;
    const tick = () => saved.current();

    const start = () => {
      if (id !== null) return;
      tick(); // immediate refresh on (re)start
      id = setInterval(tick, intervalMs);
    };
    const stop = () => {
      if (id !== null) {
        clearInterval(id);
        id = null;
      }
    };
    const onVisibility = () => (document.hidden ? stop() : start());

    if (!document.hidden) start();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      stop();
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [intervalMs, enabled]);
}
