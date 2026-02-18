/**
 * Tracks recently used table identifiers in localStorage.
 * Used to boost recently accessed tables in autocomplete.
 */

import { STORAGE_KEYS } from "./constants";

const MAX_RECENT = 20;

/** Add a table to the recent list. Moves it to front if already present. */
export function addRecentTable(identifier: string): void {
  const recent = getRecentTables();
  const filtered = recent.filter((t) => t !== identifier);
  const updated = [identifier, ...filtered].slice(0, MAX_RECENT);
  try {
    localStorage.setItem(STORAGE_KEYS.RECENT_TABLES, JSON.stringify(updated));
  } catch {
    // localStorage full or unavailable - silently ignore
  }
}

/** Get the ordered list of recently used tables (most recent first). */
export function getRecentTables(): string[] {
  try {
    const stored = localStorage.getItem(STORAGE_KEYS.RECENT_TABLES);
    if (!stored) return [];
    const parsed = JSON.parse(stored);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((t): t is string => typeof t === "string");
  } catch {
    return [];
  }
}

/** Clear all recent tables. */
export function clearRecentTables(): void {
  try {
    localStorage.removeItem(STORAGE_KEYS.RECENT_TABLES);
  } catch {
    // ignore
  }
}
