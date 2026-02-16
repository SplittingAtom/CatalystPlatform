/**
 * API client for Query History module
 */

import { getAuthToken } from "./client";
import type {
  QueryHistoryItem,
  QueryHistoryListFilters,
  QueryHistoryListResponse,
  QueryHistoryCreateRequest,
  QueryAnalytics,
} from "@/types/query-history";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

function getHeaders(): HeadersInit {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };
  const authToken = getAuthToken();
  if (authToken) {
    headers["Authorization"] = `Bearer ${authToken}`;
  }
  return headers;
}

/**
 * Extract table references (catalog.namespace.table) from SQL.
 */
export function extractTableRefs(sql: string): string[] {
  const pattern =
    /(?:FROM|JOIN)\s+([a-zA-Z_]\w*\.[a-zA-Z_]\w*\.[a-zA-Z_]\w*)/gi;
  const refs = new Set<string>();
  let match;
  while ((match = pattern.exec(sql))) {
    refs.add(match[1].toLowerCase());
  }
  return [...refs];
}

/**
 * Record a single query execution (fire-and-forget).
 */
export async function recordQueryExecution(
  item: QueryHistoryCreateRequest
): Promise<QueryHistoryItem | null> {
  try {
    const response = await fetch(`${API_BASE}/query-history`, {
      method: "POST",
      headers: getHeaders(),
      body: JSON.stringify(item),
    });
    if (!response.ok) return null;
    return await response.json();
  } catch {
    // Fire-and-forget: fall back to localStorage
    addToQueryHistoryLocal({
      sql: item.sql,
      status: item.status,
      rowCount: item.rowCount ?? null,
      durationMs: item.durationMs ?? null,
      executedAt: item.executedAt || new Date().toISOString(),
      errorMessage: item.errorMessage ?? undefined,
    });
    return null;
  }
}

/**
 * Bulk import history entries (for migration from localStorage).
 */
export async function bulkImportHistory(
  items: QueryHistoryCreateRequest[]
): Promise<{ success: boolean; imported: number }> {
  const response = await fetch(`${API_BASE}/query-history/bulk`, {
    method: "POST",
    headers: getHeaders(),
    body: JSON.stringify({ items }),
  });
  if (!response.ok) {
    const err = await response.text();
    throw new Error(err);
  }
  return await response.json();
}

/**
 * List query history with filters and pagination.
 */
export async function listQueryHistory(
  filters?: QueryHistoryListFilters
): Promise<QueryHistoryListResponse> {
  const params = new URLSearchParams();
  if (filters) {
    if (filters.search) params.set("search", filters.search);
    if (filters.status) params.set("status", filters.status);
    if (filters.dateFrom) params.set("dateFrom", filters.dateFrom);
    if (filters.dateTo) params.set("dateTo", filters.dateTo);
    if (filters.minDurationMs != null)
      params.set("minDurationMs", String(filters.minDurationMs));
    if (filters.maxDurationMs != null)
      params.set("maxDurationMs", String(filters.maxDurationMs));
    if (filters.tableFilter) params.set("tableFilter", filters.tableFilter);
    if (filters.backend) params.set("backend", filters.backend);
    if (filters.page) params.set("page", String(filters.page));
    if (filters.limit) params.set("limit", String(filters.limit));
    if (filters.sortBy) params.set("sortBy", filters.sortBy);
    if (filters.sortOrder) params.set("sortOrder", filters.sortOrder);
  }

  const url = `${API_BASE}/query-history${params.toString() ? `?${params}` : ""}`;
  const response = await fetch(url, { headers: getHeaders() });
  if (!response.ok) {
    throw new Error(`Failed to fetch history: ${response.status}`);
  }
  return await response.json();
}

/**
 * Delete a single history entry.
 */
export async function deleteHistoryItem(id: string): Promise<boolean> {
  const response = await fetch(`${API_BASE}/query-history/${id}`, {
    method: "DELETE",
    headers: getHeaders(),
  });
  return response.ok;
}

/**
 * Clear all history for the current user.
 */
export async function clearAllHistory(): Promise<{ deleted: number }> {
  const response = await fetch(`${API_BASE}/query-history?confirm=true`, {
    method: "DELETE",
    headers: getHeaders(),
  });
  if (!response.ok) {
    throw new Error("Failed to clear history");
  }
  return await response.json();
}

/**
 * Get query analytics.
 */
export async function getQueryAnalytics(
  days: number = 30
): Promise<QueryAnalytics> {
  const response = await fetch(
    `${API_BASE}/query-history/analytics?days=${days}`,
    { headers: getHeaders() }
  );
  if (!response.ok) {
    throw new Error("Failed to fetch analytics");
  }
  return await response.json();
}

/**
 * Export query history as CSV or JSON (returns Blob).
 */
export async function exportHistory(
  filters: QueryHistoryListFilters | undefined,
  format: "csv" | "json"
): Promise<Blob> {
  const params = new URLSearchParams();
  params.set("format", format);
  if (filters) {
    if (filters.search) params.set("search", filters.search);
    if (filters.status) params.set("status", filters.status);
    if (filters.dateFrom) params.set("dateFrom", filters.dateFrom);
    if (filters.dateTo) params.set("dateTo", filters.dateTo);
    if (filters.minDurationMs != null)
      params.set("minDurationMs", String(filters.minDurationMs));
    if (filters.maxDurationMs != null)
      params.set("maxDurationMs", String(filters.maxDurationMs));
    if (filters.tableFilter) params.set("tableFilter", filters.tableFilter);
    if (filters.backend) params.set("backend", filters.backend);
    if (filters.sortOrder) params.set("sortOrder", filters.sortOrder);
  }

  const response = await fetch(
    `${API_BASE}/query-history/export?${params}`,
    { headers: getHeaders() }
  );
  if (!response.ok) {
    throw new Error("Failed to export history");
  }
  return await response.blob();
}

// ============================================================================
// localStorage fallback (used when API is unreachable)
// ============================================================================

import { STORAGE_KEYS } from "@/lib/constants";

const HISTORY_STORAGE_KEY = STORAGE_KEYS.QUERY_HISTORY;
const MAX_HISTORY_ITEMS = 100;

interface LocalHistoryItem {
  id: string;
  sql: string;
  executedAt: string;
  rowCount: number | null;
  durationMs: number | null;
  status: "success" | "error";
  errorMessage?: string;
}

function addToQueryHistoryLocal(item: Omit<LocalHistoryItem, "id">) {
  try {
    const stored = localStorage.getItem(HISTORY_STORAGE_KEY);
    let history: LocalHistoryItem[] = [];
    if (stored) {
      try {
        history = JSON.parse(stored);
      } catch {
        // Invalid JSON, start fresh
      }
    }

    const newItem: LocalHistoryItem = {
      ...item,
      id: `history-${Date.now()}-${Math.random().toString(36).substring(2, 9)}`,
    };

    history.unshift(newItem);
    if (history.length > MAX_HISTORY_ITEMS) {
      history = history.slice(0, MAX_HISTORY_ITEMS);
    }
    localStorage.setItem(HISTORY_STORAGE_KEY, JSON.stringify(history));
  } catch {
    // Silently fail
  }
}
