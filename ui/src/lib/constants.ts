/**
 * Application-wide constants extracted from magic values across the codebase.
 */

// ============================================================================
// LocalStorage Keys
// ============================================================================

export const STORAGE_KEYS = {
  ACTIVE_TAB: "catalyst-active-tab",
  QUERY_MODE: "catalyst-query-mode",
  TERMINAL_HEIGHT: "catalyst-terminal-height",
  QUERY_HISTORY: "catalyst-query-history",
  HISTORY_MIGRATED: "catalyst-history-migrated",
  SAVED_QUERIES: "catalyst-saved-queries",
  QUERIES_MIGRATED: "catalyst-queries-migrated",
  QUERY_TABS: "catalyst-query-tabs",
  RECENT_TABLES: "catalyst-recent-tables",
} as const;

// ============================================================================
// Panel & Editor Dimensions
// ============================================================================

export const SQL_EDITOR = {
  DEFAULT_HEIGHT: 150,
  MIN_HEIGHT: 100,
  MAX_HEIGHT: 600,
} as const;

export const VISUAL_PIPELINE = {
  PROPERTIES_DEFAULT_HEIGHT: 280,
  PROPERTIES_MIN_HEIGHT: 150,
  PROPERTIES_MAX_HEIGHT: 500,
  PREVIEW_MAX_ROWS: 100,
} as const;

// ============================================================================
// Polling & Timer Intervals (ms)
// ============================================================================

export const INTERVALS = {
  HEALTH_CHECK: 30_000,
  STORAGE_REFRESH: 60_000,
  COPY_FEEDBACK: 2_000,
  DEBOUNCE_STANDARD: 300,
  DEBOUNCE_FAST: 200,
  SUCCESS_MESSAGE: 3_000,
} as const;

// ============================================================================
// Data Limits
// ============================================================================

export const LIMITS = {
  VIEWS_FETCH: 1_000,
  GISTS_WINDOW_WIDTH: 1_200,
  GISTS_WINDOW_HEIGHT: 800,
  ADMIN_WINDOW_WIDTH: 1_400,
  ADMIN_WINDOW_HEIGHT: 900,
} as const;

// ============================================================================
// Visual Query Builder Table Card Dimensions
// ============================================================================

export const TABLE_CARD = {
  WIDTH: 240,
  HEADER_HEIGHT: 56,
  DEFAULT_SCROLL_HEIGHT: 128,
  MIN_SCROLL_HEIGHT: 64,
  MAX_SCROLL_HEIGHT: 400,
  FOOTER_HEIGHT: 32,
  SELECT_ALL_HEIGHT: 28,
} as const;

// ============================================================================
// Visual Query Builder Z-Index Layers
// ============================================================================

export const Z_INDEX = {
  JOIN_LINES: 10,
  TABLE_CARDS: 20,
  JOIN_BOXES: 30,
  // ERD Builder layers
  ERD_RELATIONSHIP_LINES: 10,
  ERD_NODES: 20,
  ERD_RELATIONSHIP_LABELS: 30,
} as const;
