/**
 * TypeScript types for the Query History module.
 */

export type QueryStatus = "success" | "error";

export interface QueryHistoryItem {
  id: string;
  user_id: string;
  sql: string;
  status: QueryStatus;
  row_count: number | null;
  duration_ms: number | null;
  error_message: string | null;
  backend: string;
  tables_referenced: string[];
  executed_at: string;
  created_at: string;
}

export interface QueryHistoryListFilters {
  search?: string;
  status?: QueryStatus;
  dateFrom?: string;
  dateTo?: string;
  minDurationMs?: number;
  maxDurationMs?: number;
  tableFilter?: string;
  backend?: string;
  page?: number;
  limit?: number;
  sortBy?: string;
  sortOrder?: "asc" | "desc";
}

export interface QueryHistoryListResponse {
  items: QueryHistoryItem[];
  total: number;
  page: number;
  limit: number;
  has_more: boolean;
}

export interface QueryHistoryCreateRequest {
  sql: string;
  status: QueryStatus;
  rowCount?: number | null;
  durationMs?: number | null;
  errorMessage?: string | null;
  backend?: string;
  tablesReferenced?: string[];
  executedAt?: string;
}

export interface QueryFrequencyItem {
  sql: string;
  execution_count: number;
  last_executed: string;
  avg_duration_ms: number | null;
}

export interface DailyQueryCount {
  date: string;
  count: number;
}

export interface QueryAnalytics {
  total_queries: number;
  success_count: number;
  error_count: number;
  avg_duration_ms: number | null;
  most_frequent: QueryFrequencyItem[];
  slowest: QueryHistoryItem[];
  queries_per_day: DailyQueryCount[];
}
