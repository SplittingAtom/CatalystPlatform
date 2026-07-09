/**
 * Opens the unified Systems Admin UI (/admin) in its own browser window.
 *
 * The window is named so repeated opens focus/reuse the existing admin
 * window instead of spawning duplicates. Auth session and theme are shared
 * with the main app via localStorage.
 */

import { LIMITS } from "@/lib/constants";

export type AdminSection = "configurations" | "infrastructure";

export const ADMIN_SECTIONS: readonly AdminSection[] = [
  "configurations",
  "infrastructure",
] as const;

export function isAdminSection(value: string | null): value is AdminSection {
  return value !== null && (ADMIN_SECTIONS as readonly string[]).includes(value);
}

export function openAdminWindow(section: AdminSection = "configurations") {
  const width = LIMITS.ADMIN_WINDOW_WIDTH;
  const height = LIMITS.ADMIN_WINDOW_HEIGHT;
  const left = (window.screen.width - width) / 2;
  const top = (window.screen.height - height) / 2;
  window.open(
    `/admin?section=${section}`,
    "catalyst-admin",
    `width=${width},height=${height},left=${left},top=${top},resizable=yes,scrollbars=yes`
  );
}
