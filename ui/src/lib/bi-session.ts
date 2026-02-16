/**
 * BI Session Management
 *
 * Manages anonymous session IDs for the BI module.
 * Sessions are stored in localStorage and persist across browser sessions.
 */

import { STORAGE_KEYS } from "@/lib/constants";

const SESSION_KEY = STORAGE_KEYS.BI_SESSION_ID;

/**
 * Generate a UUID v4
 */
function generateUUID(): string {
  // Use crypto.randomUUID if available (modern browsers)
  if (typeof crypto !== "undefined" && crypto.randomUUID) {
    return crypto.randomUUID();
  }

  // Fallback for older environments
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

/**
 * Get or create a session ID.
 * The session ID is stored in localStorage and persists across browser sessions.
 *
 * @returns The session ID (UUID format)
 */
export function getSessionId(): string {
  if (typeof window === "undefined") {
    // Server-side rendering - return a temporary ID
    return generateUUID();
  }

  let sessionId = localStorage.getItem(SESSION_KEY);

  if (!sessionId) {
    sessionId = generateUUID();
    localStorage.setItem(SESSION_KEY, sessionId);
  }

  return sessionId;
}

/**
 * Get the owner ID for API requests.
 * This combines the "anon:" prefix with the session ID.
 *
 * @returns The owner ID in format "anon:{uuid}"
 */
export function getOwnerId(): string {
  return `anon:${getSessionId()}`;
}

/**
 * Clear the current session.
 * This will generate a new session ID on the next getSessionId() call.
 */
export function clearSession(): void {
  if (typeof window !== "undefined") {
    localStorage.removeItem(SESSION_KEY);
  }
}

/**
 * Check if a session exists.
 *
 * @returns True if a session ID exists in localStorage
 */
export function hasSession(): boolean {
  if (typeof window === "undefined") {
    return false;
  }
  return localStorage.getItem(SESSION_KEY) !== null;
}
