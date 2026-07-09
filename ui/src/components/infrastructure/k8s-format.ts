/**
 * Tiny formatting helpers shared by the k8s infrastructure tabs.
 */

export function formatAge(seconds: number): string {
  if (seconds < 60) return `${seconds}s`;
  const m = Math.floor(seconds / 60);
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h`;
  const d = Math.floor(h / 24);
  return `${d}d`;
}

/**
 * Convert a kubernetes resource quantity (e.g. "16Gi", "8", "100m") into a
 * compact human-friendly string. Unrecognized inputs are returned as-is.
 */
export function formatQuantity(q: string | null | undefined): string {
  if (!q) return "—";
  // Memory: e.g. "16384Mi", "16Gi" - already compact.
  // CPU: "8" cores, "7800m" millicores -> "7.8 cores"
  const m = q.match(/^(\d+)m$/);
  if (m) {
    const n = parseInt(m[1], 10);
    return `${(n / 1000).toFixed(1)} cores`;
  }
  const c = q.match(/^\d+$/);
  if (c) return `${q} ${q === "1" ? "core" : "cores"}`;
  return q;
}
