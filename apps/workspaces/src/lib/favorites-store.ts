"use client";

import { useSyncExternalStore } from "react";
import { addFavorite, getFavorites, removeFavorite, type FavoriteEntity } from "@/lib/api";

/**
 * Which entities the current user has starred, shared across every component
 * on the page (spec e9523fa8 D14).
 *
 * A module-level store rather than props or a context because the star appears
 * in two unrelated places — the project header and every Workload tile — and
 * each of them asking the API independently would be one request per star.
 * The first subscriber triggers the single fetch; the rest read the same set.
 */

const key = (type: FavoriteEntity, id: string) => `${type}:${id}`;

let keys: ReadonlySet<string> = new Set();
let loaded = false;
let loading: Promise<void> | null = null;
const listeners = new Set<() => void>();

const emit = () => listeners.forEach((l) => l());

function setKeys(next: Set<string>) {
  keys = next;
  emit();
}

/** Fetch once per page load; concurrent callers share the same promise. */
function ensureLoaded(): void {
  if (loaded || loading) return;
  loading = getFavorites()
    .then((f) => {
      const next = new Set<string>();
      for (const w of f.workloads) next.add(key("workload", w.id));
      for (const p of f.projects) next.add(key("project", p.ref));
      loaded = true;
      setKeys(next);
    })
    .catch(() => {
      // No session, or favorites unavailable: stars render unstarred rather
      // than blocking the page. A later toggle will surface the real error.
      loaded = true;
      emit();
    })
    .finally(() => { loading = null; });
}

/** Force a refetch — used after the home page mutates a star elsewhere. */
export function refreshFavorites(): void {
  loaded = false;
  ensureLoaded();
}

export function useFavoriteKeys(): ReadonlySet<string> {
  return useSyncExternalStore(
    (onChange) => {
      listeners.add(onChange);
      ensureLoaded();
      return () => { listeners.delete(onChange); };
    },
    () => keys,
    () => keys, // server snapshot: nothing is starred until the client loads
  );
}

export const isStarred = (set: ReadonlySet<string>, type: FavoriteEntity, id: string): boolean =>
  set.has(key(type, id));

/**
 * Toggle a star optimistically. The UI updates immediately and rolls back if
 * the request fails; the error is rethrown so the caller can toast it.
 */
export async function toggleFavorite(type: FavoriteEntity, id: string): Promise<boolean> {
  const k = key(type, id);
  const was = keys.has(k);
  const optimistic = new Set(keys);
  if (was) optimistic.delete(k); else optimistic.add(k);
  setKeys(optimistic);

  try {
    await (was ? removeFavorite(type, id) : addFavorite(type, id));
    return !was;
  } catch (e) {
    const rolledBack = new Set(keys);
    if (was) rolledBack.add(k); else rolledBack.delete(k);
    setKeys(rolledBack);
    throw e;
  }
}
