"use client";

import { useCallback, useEffect, useState } from "react";

/**
 * State mirrored into `localStorage`, hydration-safe.
 *
 * The stored value is read AFTER mount — server render and first client render
 * both use `initial`, so Next never sees a markup mismatch. Pass `key = null`
 * to opt out of persistence entirely (the hook then behaves as `useState`).
 *
 * Used for per-project UI preferences (Variables expand state, active Workload
 * tab) where a wrong-but-brief default is cheaper than a hydration error.
 */
export function usePersistentState<T>(
  key: string | null,
  initial: T,
): [T, (value: T) => void] {
  const [value, setValue] = useState<T>(initial);

  useEffect(() => {
    if (!key) return;
    try {
      const raw = window.localStorage.getItem(key);
      if (raw !== null) setValue(JSON.parse(raw) as T);
    } catch {
      // Unreadable or corrupt entry — keep the default rather than throwing.
    }
  }, [key]);

  const set = useCallback(
    (next: T) => {
      setValue(next);
      if (!key) return;
      try {
        window.localStorage.setItem(key, JSON.stringify(next));
      } catch {
        // Quota exceeded / private mode — in-memory state is still correct.
      }
    },
    [key],
  );

  return [value, set];
}
