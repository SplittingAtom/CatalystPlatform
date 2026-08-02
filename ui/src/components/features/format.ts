/**
 * Formatting helpers for the Features module.
 */

const SECONDS_PER_DAY = 86400;
const SECONDS_PER_HOUR = 3600;
const SECONDS_PER_MINUTE = 60;

/**
 * Humanize a TTL stored in seconds as days (e.g. 604800 -> "7 days").
 */
export function formatTtl(ttlSeconds?: number | null): string {
  if (ttlSeconds == null) return "No TTL";
  const days = ttlSeconds / SECONDS_PER_DAY;
  const rounded = Number.isInteger(days) ? String(days) : days.toFixed(1);
  return `${rounded} day${days === 1 ? "" : "s"}`;
}

/**
 * Humanize an age in seconds as a relative duration (e.g. "3h ago").
 */
export function formatAge(ageSeconds?: number | null): string {
  if (ageSeconds == null) return "unknown";
  if (ageSeconds < SECONDS_PER_MINUTE) return "just now";
  if (ageSeconds < SECONDS_PER_HOUR) {
    return `${Math.floor(ageSeconds / SECONDS_PER_MINUTE)}m ago`;
  }
  if (ageSeconds < SECONDS_PER_DAY) {
    return `${Math.floor(ageSeconds / SECONDS_PER_HOUR)}h ago`;
  }
  const days = Math.floor(ageSeconds / SECONDS_PER_DAY);
  return `${days} day${days === 1 ? "" : "s"} ago`;
}
