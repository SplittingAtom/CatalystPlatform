/**
 * Personal API Keys types for Catalyst AI Datalake
 */

// Personal API key without the actual key value
export interface PersonalApiKey {
  id: string;
  user_id: string;
  name: string;
  description?: string;
  key_prefix: string; // e.g., "pk_live_abc123def456"
  is_active: boolean;
  last_used_at?: string;
  expires_at: string | null; // null = never expires
  created_at: string;
  updated_at: string;
}

// Request to create a new personal API key
export interface PersonalApiKeyCreate {
  name: string;
  description?: string;
  expires_in_days?: number | null; // 1-365, default 7; null = never expires
}

/** Expiration presets offered when creating a key. `null` = never expires. */
export const API_KEY_EXPIRATION_OPTIONS: ReadonlyArray<{
  value: string;
  days: number | null;
  label: string;
}> = [
  { value: "1", days: 1, label: "1 day" },
  { value: "7", days: 7, label: "7 days" },
  { value: "14", days: 14, label: "14 days" },
  { value: "30", days: 30, label: "30 days" },
  { value: "180", days: 180, label: "180 days" },
  { value: "365", days: 365, label: "365 days" },
  { value: "never", days: null, label: "Never" },
];

export const DEFAULT_API_KEY_EXPIRATION_OPTION = "7";

/** Map a select value from API_KEY_EXPIRATION_OPTIONS to the API payload. */
export function expirationOptionToDays(value: string): number | null | undefined {
  const option = API_KEY_EXPIRATION_OPTIONS.find((o) => o.value === value);
  return option ? option.days : undefined;
}

// Personal API key with the actual key value (only returned on create/rotate)
export interface PersonalApiKeyWithKey extends PersonalApiKey {
  api_key: string; // Full key, only shown once!
}

// Response from listing keys
export interface PersonalApiKeyListResponse {
  keys: PersonalApiKey[];
  total: number;
  max_allowed: number;
}

// Key status for UI display
export type KeyStatus = "active" | "expiring" | "expired" | "revoked";

/**
 * Determine the status of a key for UI display
 */
export function getKeyStatus(key: PersonalApiKey): KeyStatus {
  if (!key.is_active) return "revoked";
  if (!key.expires_at) return "active"; // never expires

  const expiresAt = new Date(key.expires_at);
  const now = new Date();

  if (expiresAt < now) return "expired";

  const threeDays = 3 * 24 * 60 * 60 * 1000;
  if (expiresAt.getTime() - now.getTime() < threeDays) return "expiring";

  return "active";
}

/**
 * Format a date for display
 */
export function formatKeyDate(dateString: string | null | undefined): string {
  if (!dateString) return "Never";

  const date = new Date(dateString);
  return date.toLocaleDateString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}

/**
 * Format relative time (e.g., "3 days ago", "in 5 days")
 */
export function formatRelativeTime(dateString: string | null | undefined): string {
  if (!dateString) return "Never";

  const date = new Date(dateString);
  const now = new Date();
  const diffMs = date.getTime() - now.getTime();
  const diffDays = Math.round(diffMs / (1000 * 60 * 60 * 24));

  if (diffDays === 0) return "Today";
  if (diffDays === 1) return "Tomorrow";
  if (diffDays === -1) return "Yesterday";
  if (diffDays > 0) return `in ${diffDays} days`;
  return `${Math.abs(diffDays)} days ago`;
}
