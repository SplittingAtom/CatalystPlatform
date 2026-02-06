/**
 * Personal API Keys types for Catalyst Data Platform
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
  expires_at: string;
  created_at: string;
  updated_at: string;
}

// Request to create a new personal API key
export interface PersonalApiKeyCreate {
  name: string;
  description?: string;
  expires_in_days?: number; // 1-30, default 7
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
export function formatKeyDate(dateString: string | undefined): string {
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
export function formatRelativeTime(dateString: string): string {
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
