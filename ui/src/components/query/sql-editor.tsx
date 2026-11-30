"use client";

import { useState, useEffect, useRef, useMemo, forwardRef, useImperativeHandle } from "react";
import { Play, AlertCircle, Copy, Check, Code2, History, Bookmark, Loader2, Cpu, Zap, FileSearch } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { toast } from "sonner";
import { executeSql, executeSqlViaRust, RUST_BUSY_MAX_ATTEMPTS, executeSqlPaginated, QueryResult, PaginatedQueryResult, logWorkload, getFullTableInfo } from "@/lib/api";
import { SQL_EDITOR } from "@/lib/constants";
import { useAuth } from "@/components/auth/auth-provider";
import { useCatalogData } from "@/hooks/use-catalog-data";
import { ResultsPanel } from "./results-panel";
import { CreateTableDialog } from "./create-table-dialog";
import { DatasetWizardDialog } from "@/components/features";
import { CreateViewDialog } from "./create-view-dialog";
import { SelectFieldsDialog } from "./select-fields-dialog";
import { ExplainDialog } from "./explain-dialog";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { recordQueryExecution, extractTableRefs } from "@/lib/query-history-api";
import CodeMirror, { keymap, ViewUpdate } from "@uiw/react-codemirror";
import { sql, PostgreSQL } from "@codemirror/lang-sql";
import { autocompletion, CompletionContext, CompletionResult, startCompletion } from "@codemirror/autocomplete";
import { EditorView } from "@codemirror/view";
import { oneDark } from "@codemirror/theme-one-dark";
import { tokyoNight } from "./tokyo-night-theme";
import { createSqlLinter, lintGutter } from "@/lib/sql-linter";
import { findStatementAtCursor } from "@/lib/sql-split";
import { removeColumnFromSelect, addToGroupBy, addToWhere, addToWhereWithValue, addToOrderBy, extractAllTableRefs, buildColumnTableMap, type ColumnAction } from "@/lib/sql-modifier";
import { useTheme } from "next-themes";
import { ApiHintButton } from "@/components/shared/api-hint";
import { SQL_FUNCTIONS } from "@/lib/sql-functions";
import { addRecentTable, getRecentTables } from "@/lib/recent-tables";
import type { ResultViewMode, InlineChartConfig } from "./query-tab-types";

type RightPanel = "history" | "saved" | null;

interface SqlEditorProps {
  initialSql?: string;
  onSqlChange?: (sql: string) => void;
  rightPanel?: RightPanel;
  onToggleRightPanel?: (panel: RightPanel) => void;
  initialCursorPosition?: { head: number; from: number; to: number };
  initialQueryBackend?: "rest" | "rust";
  initialEditorHeight?: number;
  initialViewMode?: ResultViewMode;
  initialChartConfig?: InlineChartConfig;
  onQueryBackendChange?: (backend: "rest" | "rust") => void;
  onEditorHeightChange?: (height: number) => void;
  onViewModeChange?: (mode: ResultViewMode) => void;
  onChartConfigChange?: (config: InlineChartConfig) => void;
}

export interface SqlEditorHandle {
  /** Insert a field name into the SELECT clause at the cursor. Returns true if successful. */
  insertFieldInSelect: (fieldName: string) => boolean;
  /** Returns the current cursor/selection position. */
  getCursorPosition: () => { head: number; from: number; to: number };
  /** Returns the current editor height in pixels. */
  getEditorHeight: () => number;
  /** Returns the current result view mode. */
  getViewMode: () => ResultViewMode;
  /** Returns the current inline chart config, if any. */
  getChartConfig: () => InlineChartConfig | undefined;
}

/**
 * Checks if the cursor position falls within a SELECT clause (between SELECT and FROM).
 * Scopes analysis to the current statement using findStatementAtCursor, then scans
 * forward tracking strings, comments, and parenthesis depth so keywords inside
 * literals or subqueries are correctly ignored.
 */
function isCursorInSelectClause(doc: string, cursorPos: number): { inSelect: boolean; selectEnd: number; fromPos: number } {
  const NO = { inSelect: false, selectEnd: -1, fromPos: -1 };

  // Scope to the statement containing the cursor
  const stmt = findStatementAtCursor(doc, cursorPos);
  if (!stmt) return NO;

  const text = doc.slice(stmt.from, stmt.to);
  const relPos = cursorPos - stmt.from;

  // Forward-scan tracking context
  let inSQ = false;  // single-quoted string
  let inDQ = false;  // double-quoted identifier
  let inLC = false;  // line comment
  let inBC = false;  // block comment
  let depth = 0;

  let lastSelectEnd = -1;
  let fromAfterSelect = -1;

  function isWordBoundary(ch: string | undefined): boolean {
    return !ch || !/\w/.test(ch);
  }

  function matchKeyword(i: number, kw: string): boolean {
    if (i + kw.length > text.length) return false;
    if (text.slice(i, i + kw.length).toUpperCase() !== kw) return false;
    return isWordBoundary(text[i - 1]) && isWordBoundary(text[i + kw.length]);
  }

  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    const next = text[i + 1];

    // --- String / comment state machine (mirrors sql-split.ts) ---
    if (!inSQ && !inDQ && !inBC && !inLC) {
      if (ch === "-" && next === "-") { inLC = true; i++; continue; }
      if (ch === "/" && next === "*") { inBC = true; i++; continue; }
    }
    if (inLC) { if (ch === "\n") inLC = false; continue; }
    if (inBC) { if (ch === "*" && next === "/") { inBC = false; i++; } continue; }
    if ((inSQ || inDQ) && ch === "\\") { i++; continue; }
    if (!inDQ && ch === "'") {
      if (inSQ) { if (next === "'") { i++; continue; } inSQ = false; } else { inSQ = true; }
      continue;
    }
    if (!inSQ && ch === '"') {
      if (inDQ) { if (next === '"') { i++; continue; } inDQ = false; } else { inDQ = true; }
      continue;
    }

    // --- Track parentheses ---
    if (ch === "(") { depth++; continue; }
    if (ch === ")") { depth--; continue; }

    // --- Keyword detection at depth 0 only ---
    if (depth !== 0 || inSQ || inDQ) continue;

    // SELECT keyword: record if it ends before cursor
    if (matchKeyword(i, "SELECT")) {
      let kwEnd = i + 6;
      // Skip DISTINCT if immediately following
      const afterSel = text.slice(kwEnd);
      const dm = afterSel.match(/^\s*DISTINCT\b/i);
      if (dm) kwEnd += dm[0].length;

      if (kwEnd <= relPos) {
        lastSelectEnd = kwEnd;
        fromAfterSelect = -1; // reset FROM for new SELECT
      }
      i += 5; // skip rest of keyword
      continue;
    }

    // FROM keyword: record the first one after the current SELECT
    if (lastSelectEnd !== -1 && fromAfterSelect === -1 && i >= lastSelectEnd && matchKeyword(i, "FROM")) {
      fromAfterSelect = i;
      i += 3;
      continue;
    }
  }

  if (lastSelectEnd === -1 || relPos < lastSelectEnd) return NO;

  // Convert back to absolute positions
  const absSelectEnd = lastSelectEnd + stmt.from;
  const absFromPos = fromAfterSelect !== -1 ? fromAfterSelect + stmt.from : -1;

  // Cursor must be strictly before FROM (>= means cursor is ON the FROM keyword)
  const boundary = absFromPos !== -1 ? absFromPos : stmt.to;
  if (cursorPos >= boundary) return NO;

  return { inSelect: true, selectEnd: absSelectEnd, fromPos: absFromPos };
}

// SQL keywords for autocomplete
/** Best-guess spine timestamp column from a result schema: prefer
 * conventional names, fall back to the first timestamp/date-typed column. */
function guessTimestampColumn(
  schema?: Array<{ name: string; type: string }>
): string | undefined {
  if (!schema?.length) return undefined;
  const names = ["as_of", "event_time", "event_ts", "ts", "timestamp", "date"];
  const byName = schema.find((c) => names.includes(c.name.toLowerCase()));
  const byType = schema.find((c) => /timestamp|date/i.test(c.type));
  return (byName ?? byType)?.name;
}

const SQL_KEYWORDS = [
  "SELECT", "FROM", "WHERE", "JOIN", "LEFT", "RIGHT", "INNER", "OUTER", "FULL",
  "ON", "AND", "OR", "NOT", "IN", "LIKE", "BETWEEN", "IS", "NULL", "AS",
  "ORDER", "BY", "ASC", "DESC", "GROUP", "HAVING", "LIMIT", "OFFSET",
  "UNION", "ALL", "DISTINCT", "COUNT", "SUM", "AVG", "MIN", "MAX",
  "INSERT", "INTO", "VALUES", "UPDATE", "SET", "DELETE", "CREATE", "TABLE",
  "ALTER", "DROP", "INDEX", "VIEW", "CASE", "WHEN", "THEN", "ELSE", "END",
  "CAST", "COALESCE", "NULLIF", "EXISTS", "ANY", "SOME", "TRUE", "FALSE",
];

export const SqlEditor = forwardRef<SqlEditorHandle, SqlEditorProps>(function SqlEditor(
  {
    initialSql = "",
    onSqlChange,
    rightPanel,
    onToggleRightPanel,
    initialCursorPosition,
    initialQueryBackend,
    initialEditorHeight,
    initialViewMode,
    initialChartConfig,
    onQueryBackendChange,
    onEditorHeightChange,
    onViewModeChange,
    onChartConfigChange,
  },
  ref
) {
  const { user, isLoading: authLoading } = useAuth();
  const { allNames: tableNames } = useCatalogData();
  const [sqlValue, setSqlValue] = useState(initialSql);
  const [result, setResult] = useState<PaginatedQueryResult | QueryResult | null>(null);
  const [currentSql, setCurrentSql] = useState<string>("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [queryTime, setQueryTime] = useState<number | null>(null);
  const [copied, setCopied] = useState(false);
  const [tableSchemas, setTableSchemas] = useState<Map<string, Array<{ name: string; type: string }>>>(new Map());
  const [loadingSchemas, setLoadingSchemas] = useState<Set<string>>(new Set());
  const [elapsedTime, setElapsedTime] = useState<number>(0);
  const [ctasDialogOpen, setCtasDialogOpen] = useState(false);
  const [createViewDialogOpen, setCreateViewDialogOpen] = useState(false);
  const [datasetWizardOpen, setDatasetWizardOpen] = useState(false);
  const [explainDialogOpen, setExplainDialogOpen] = useState(false);
  const [queryBackend, setQueryBackendState] = useState<"rest" | "rust">(initialQueryBackend ?? "rest");
  const [viewMode, setViewModeState] = useState<ResultViewMode>(initialViewMode ?? "table");
  const [chartConfig, setChartConfigState] = useState<InlineChartConfig | undefined>(initialChartConfig);
  const [columnPickerOpen, setColumnPickerOpen] = useState(false);
  const [columnPickerTable, setColumnPickerTable] = useState<string | null>(null);
  const [columnPickerColumns, setColumnPickerColumns] = useState<Array<{ name: string; type: string }>>([]);
  const timerRef = useRef<NodeJS.Timeout | null>(null);
  const { resolvedTheme } = useTheme();
  const editorRef = useRef<EditorView | null>(null);
  // Track cursor/selection position independently via onUpdate to avoid stale state
  const selectionRef = useRef<{ head: number; from: number; to: number }>({ head: 0, from: 0, to: 0 });

  // Resizable editor height
  const [editorHeight, setEditorHeightState] = useState<number>(initialEditorHeight ?? SQL_EDITOR.DEFAULT_HEIGHT);
  const resizeDrag = useRef<{ startY: number; startH: number } | null>(null);

  // Elapsed timer during query execution
  useEffect(() => {
    if (loading) {
      setElapsedTime(0);
      timerRef.current = setInterval(() => {
        setElapsedTime(prev => prev + 100);
      }, 100);
    } else {
      if (timerRef.current) {
        clearInterval(timerRef.current);
        timerRef.current = null;
      }
    }
    return () => {
      if (timerRef.current) clearInterval(timerRef.current);
    };
  }, [loading]);

  // Sync with parent
  useEffect(() => {
    if (initialSql !== sqlValue) {
      setSqlValue(initialSql);
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialSql]);

  // Resize handle: listen for mousemove/mouseup globally
  useEffect(() => {
    function onMouseMove(e: MouseEvent) {
      if (!resizeDrag.current) return;
      const delta = e.clientY - resizeDrag.current.startY;
      setEditorHeight(Math.max(SQL_EDITOR.MIN_HEIGHT, Math.min(SQL_EDITOR.MAX_HEIGHT, resizeDrag.current.startH + delta)));
    }
    function onMouseUp() {
      if (!resizeDrag.current) return;
      resizeDrag.current = null;
      document.body.style.cursor = '';
      document.body.style.userSelect = '';
    }
    document.addEventListener('mousemove', onMouseMove);
    document.addEventListener('mouseup', onMouseUp);
    return () => {
      document.removeEventListener('mousemove', onMouseMove);
      document.removeEventListener('mouseup', onMouseUp);
    };
  }, []);

  function handleResizeStart(e: React.MouseEvent) {
    resizeDrag.current = { startY: e.clientY, startH: editorHeight };
    document.body.style.cursor = 'row-resize';
    document.body.style.userSelect = 'none';
    e.preventDefault();
  }

  // Table/view names for autocomplete are provided by useCatalogData()

  // Fetch table schema for column completion
  const fetchTableSchema = async (tableName: string) => {
    // Already cached or loading
    if (tableSchemas.has(tableName) || loadingSchemas.has(tableName)) {
      return;
    }

    // Parse the table identifier (catalog.namespace.table)
    const parts = tableName.split(".");
    if (parts.length !== 3) {
      return;
    }

    const [catalog, namespace, table] = parts;

    // Mark as loading
    setLoadingSchemas((prev) => new Set(prev).add(tableName));

    const result = await getFullTableInfo(catalog, namespace, table);

    if (result.data?.schema) {
      setTableSchemas((prev) => {
        const next = new Map(prev);
        next.set(
          tableName,
          result.data!.schema.map((col) => ({ name: col.name, type: col.type }))
        );
        return next;
      });
    }

    setLoadingSchemas((prev) => {
      const next = new Set(prev);
      next.delete(tableName);
      return next;
    });

    // After schema loads, re-trigger autocomplete so column suggestions appear
    if (result.data?.schema) {
      setTimeout(() => {
        if (editorRef.current) {
          startCompletion(editorRef.current);
        }
      }, 100);
    }
  };

  /**
   * Map Iceberg column type to CodeMirror completion icon type.
   */
  function completionTypeForColumn(icebergType: string): string {
    const t = icebergType.toLowerCase();
    if (t.includes("string") || t.includes("varchar") || t.includes("char")) return "text";
    if (t.includes("bool")) return "keyword";
    if (t.includes("timestamp") || t.includes("date") || t.includes("time")) return "class";
    // Numeric types: int, long, float, double, decimal, etc.
    return "variable";
  }

  /**
   * Resolve alias or full table name before dot to a known table path.
   * Returns the table path for schema lookup, or null if not found.
   */
  const resolveTableFromPrefix = (doc: string, pos: number): string | null => {
    const textBefore = doc.slice(0, pos);

    // 1. Full table identifier: catalog.namespace.table.
    const fullTableMatch = textBefore.match(/(\w+\.\w+\.\w+)\.(\w*)$/);
    if (fullTableMatch) {
      const tableName = fullTableMatch[1];
      if (tableNames.includes(tableName)) return tableName;
    }

    // 2. Alias resolution: alias. → look up what alias maps to
    const aliasMatch = textBefore.match(/\b(\w+)\.(\w*)$/);
    if (aliasMatch) {
      const alias = aliasMatch[1];
      // Extract table references from the current SQL
      const allRefs = extractAllTableRefs(doc);
      for (const ref of allRefs) {
        if (ref.alias?.toLowerCase() === alias.toLowerCase()) {
          return ref.path;
        }
      }
      // Check if the alias is itself a table path segment (partial dotted)
      // Already handled by fullTableMatch above
    }

    return null;
  };

  // Custom autocomplete function
  const customAutocompletion = useMemo(() => {
    return autocompletion({
      override: [
        (context: CompletionContext): CompletionResult | null => {
          const doc = context.state.doc.toString();
          const pos = context.pos;

          // ── Column completion after table. or alias. ──
          const tableName = resolveTableFromPrefix(doc, pos);
          if (tableName) {
            // Trigger schema fetch if not cached
            if (!tableSchemas.has(tableName) && !loadingSchemas.has(tableName)) {
              fetchTableSchema(tableName);
            }

            const schema = tableSchemas.get(tableName);
            if (schema && schema.length > 0) {
              const columnWord = context.matchBefore(/\w*/);
              const from = columnWord ? columnWord.from : pos;

              const columnOptions = schema.map((col) => ({
                label: col.name,
                type: completionTypeForColumn(col.type),
                detail: col.type,
                boost: 3,
              }));

              return {
                from,
                options: columnOptions,
                validFor: /^\w*$/,
              };
            }

            if (loadingSchemas.has(tableName)) return null;
          }

          // ── Default: keywords, tables, and functions ──
          const word = context.matchBefore(/[\w.]*/);
          if (!word || (word.from === word.to && !context.explicit)) {
            return null;
          }

          const recentTables = getRecentTables();
          const recentSet = new Set(recentTables);
          const wordLower = word.text.toLowerCase();

          // Determine if we're after a dot (in which case don't show functions)
          const charBeforeWord = word.from > 0 ? doc[word.from - 1] : "";
          const afterDot = charBeforeWord === ".";

          const options = [
            // SQL keywords
            ...SQL_KEYWORDS.map((kw) => ({
              label: kw,
              type: "keyword" as const,
              boost: kw.toUpperCase().startsWith(word.text.toUpperCase()) ? 2 : 0,
            })),

            // Table names with recent-table boosting
            ...tableNames.map((name) => {
              const isRecent = recentSet.has(name);
              const matchBoost = name.toLowerCase().startsWith(wordLower) ? 3 : 0;
              return {
                label: name,
                type: "class" as const,
                detail: isRecent ? "table (recent)" : "table",
                boost: matchBoost + (isRecent ? 5 : 0),
              };
            }),

            // Function completions (only when not after a dot)
            ...(!afterDot ? SQL_FUNCTIONS.map((fn) => ({
              label: fn.name,
              type: "function" as const,
              detail: fn.signature,
              info: fn.description,
              boost: fn.name.toUpperCase().startsWith(word.text.toUpperCase()) ? 1 : -1,
            })) : []),
          ];

          return {
            from: word.from,
            options,
            validFor: /^[\w.]*$/,
          };
        },
      ],
    });
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tableNames, tableSchemas, loadingSchemas]);

  function handleSqlChange(value: string, viewUpdate: ViewUpdate) {
    setSqlValue(value);
    onSqlChange?.(value);
    // Also keep a backup ref from onChange in case onCreateEditor didn't fire
    if (!editorRef.current) {
      editorRef.current = viewUpdate.view;
    }
  }

  function setQueryBackend(backend: "rest" | "rust") {
    setQueryBackendState(backend);
    onQueryBackendChange?.(backend);
  }

  function setEditorHeight(h: number) {
    setEditorHeightState(h);
    onEditorHeightChange?.(h);
  }

  function setViewMode(mode: ResultViewMode) {
    setViewModeState(mode);
    onViewModeChange?.(mode);
  }

  function setChartConfig(config: InlineChartConfig) {
    setChartConfigState(config);
    onChartConfigChange?.(config);
  }

  function handleCreateEditor(view: EditorView) {
    editorRef.current = view;
    // Restore cursor position from tab state
    if (initialCursorPosition) {
      const docLen = view.state.doc.length;
      const head = Math.min(initialCursorPosition.head, docLen);
      const from = Math.min(initialCursorPosition.from, docLen);
      const to = Math.min(initialCursorPosition.to, docLen);
      view.dispatch({ selection: { anchor: from, head: to === from ? head : to } });
    }
  }

  // Stable extension that tracks cursor/selection on every editor state change.
  // Uses a ref-based callback to avoid re-creating extensions on every render.
  // NOTE: This callback must not close over React state - it only writes to selectionRef.
  const selectionListenerRef = useRef((update: ViewUpdate) => {
    const sel = update.state.selection.main;
    selectionRef.current = { head: sel.head, from: sel.from, to: sel.to };
  });
  const selectionListener = useMemo(
    () => EditorView.updateListener.of((update) => selectionListenerRef.current(update)),
    []
  );

  // Get the SQL to execute: selected text, or the statement under the cursor.
  // Statements are delimited by semicolons (respecting string literals and comments).
  // Reads from selectionRef which is updated synchronously via the updateListener extension.
  function getExecutableSql(): string {
    const view = editorRef.current;
    if (!view) return sqlValue.trim();

    const { head, from, to } = selectionRef.current;
    const doc = view.state.doc.toString();

    // If there's a text selection, use it
    if (from !== to) {
      return view.state.sliceDoc(from, to).trim().replace(/;\s*$/, "");
    }

    // No selection: find the statement under the cursor
    const stmt = findStatementAtCursor(doc, head);
    return stmt?.text ?? doc.trim();
  }

  async function handleExecute(explicitSql?: string) {
    if (loading) return;
    const sqlToExecute = explicitSql ?? getExecutableSql();
    if (!sqlToExecute) return;

    setLoading(true);
    setError(null);
    setQueryTime(null);
    setCurrentSql(sqlToExecute);

    const startTime = Date.now();
    // Execute via selected backend
    // DuckDB uses paginated API; Rust uses existing non-paginated API
    const response = queryBackend === "rust"
      ? await executeSqlViaRust(sqlToExecute, {
          onBusyRetry: (attempt) =>
            toast.info(`DataFusion engine is busy, retrying (${attempt}/${RUST_BUSY_MAX_ATTEMPTS - 1})…`),
        })
      : await executeSqlPaginated(sqlToExecute, 100, 0);
    const endTime = Date.now();
    const durationMs = endTime - startTime;

    if (response.error) {
      setError(response.error);
      setResult(null);
      setCurrentSql("");
      logWorkload("query", "query_failed", {
        sql: sqlToExecute.substring(0, 100),
        error: response.error,
        backend: queryBackend,
      });
      // Add to history even on error (fire-and-forget)
      recordQueryExecution({
        sql: sqlToExecute,
        status: "error",
        durationMs: durationMs,
        errorMessage: response.error,
        backend: queryBackend === "rust" ? "datafusion" : "duckdb",
        tablesReferenced: extractTableRefs(sqlToExecute),
        executedAt: new Date().toISOString(),
      }).catch(() => {});
    } else if (response.data) {
      setResult(response.data);
      setQueryTime(durationMs);
      // Record recently used tables for autocomplete boosting
      const refs = extractAllTableRefs(sqlToExecute);
      for (const ref of refs) {
        addRecentTable(ref.path);
      }
      logWorkload("query", "query_executed", {
        sql: sqlToExecute.substring(0, 100),
        rows: response.data.row_count,
        duration_ms: durationMs,
        backend: queryBackend,
      });
      // Add to history on success (fire-and-forget)
      recordQueryExecution({
        sql: sqlToExecute,
        status: "success",
        rowCount: response.data.row_count,
        durationMs: durationMs,
        backend: queryBackend === "rust" ? "datafusion" : "duckdb",
        tablesReferenced: extractTableRefs(sqlToExecute),
        executedAt: new Date().toISOString(),
      }).catch(() => {});
    }

    setLoading(false);
  }

  function handleColumnAction(action: ColumnAction, columnName: string, columnType: string) {
    if (!currentSql || loading) return;

    // Extract all table references and build column-to-table mapping
    const tableRefs = extractAllTableRefs(currentSql);
    const columnTableMap = tableRefs.length > 0
      ? buildColumnTableMap(tableRefs, tableSchemas)
      : new Map<string, string>();

    // Qualify a column name with its source table reference
    const qualify = (col: string): string => {
      const ref = columnTableMap.get(col.toLowerCase());
      // Fallback: if only one table, use it; otherwise leave unqualified
      if (!ref && tableRefs.length === 1) return `${tableRefs[0].ref}.${col}`;
      return ref ? `${ref}.${col}` : col;
    };

    const qualifiedName = qualify(columnName);
    const allColumns = result?.schema?.map((c) => qualify(c.name)) ?? [];

    let modified: string | null = null;

    switch (action) {
      case "remove":
        modified = removeColumnFromSelect(currentSql, columnName, allColumns);
        if (modified === null) {
          toast.error("Cannot remove the last column from SELECT");
          return;
        }
        break;
      case "groupBy":
        modified = addToGroupBy(currentSql, qualifiedName);
        break;
      case "where":
        modified = addToWhere(currentSql, qualifiedName, columnType);
        break;
      case "orderBy":
        modified = addToOrderBy(currentSql, qualifiedName);
        break;
    }

    if (!modified || modified === currentSql) return;

    // Update the editor content
    setSqlValue(modified);
    onSqlChange?.(modified);

    if (editorRef.current) {
      const view = editorRef.current;
      view.dispatch({
        changes: { from: 0, to: view.state.doc.length, insert: modified },
      });
    }

    // Re-execute with modified SQL
    handleExecute(modified);
  }

  function handleFilterValue(columnName: string, value: string, columnType: string) {
    if (!currentSql || loading) return;

    // Qualify column name the same way as handleColumnAction
    const tableRefs = extractAllTableRefs(currentSql);
    const columnTableMap = tableRefs.length > 0
      ? buildColumnTableMap(tableRefs, tableSchemas)
      : new Map<string, string>();

    const ref = columnTableMap.get(columnName.toLowerCase());
    const qualifiedName = ref
      ? `${ref}.${columnName}`
      : tableRefs.length === 1
        ? `${tableRefs[0].ref}.${columnName}`
        : columnName;

    const modified = addToWhereWithValue(currentSql, qualifiedName, value, columnType);
    if (!modified || modified === currentSql) return;

    setSqlValue(modified);
    onSqlChange?.(modified);

    if (editorRef.current) {
      const view = editorRef.current;
      view.dispatch({
        changes: { from: 0, to: view.state.doc.length, insert: modified },
      });
    }

    handleExecute(modified);
  }

  // Format SQL query
  function handleFormat() {
    // Basic SQL formatting
    let formatted = sqlValue
      // Add newlines before major keywords
      .replace(/\b(SELECT|FROM|WHERE|JOIN|LEFT JOIN|RIGHT JOIN|INNER JOIN|OUTER JOIN|FULL JOIN|ON|AND|OR|ORDER BY|GROUP BY|HAVING|LIMIT|UNION|INSERT|UPDATE|DELETE|SET|VALUES)\b/gi,
        (match) => `\n${match.toUpperCase()}`)
      // Clean up multiple newlines
      .replace(/\n{3,}/g, "\n\n")
      // Trim leading newline
      .replace(/^\n+/, "")
      // Add proper indentation
      .split("\n")
      .map((line, index) => {
        const trimmed = line.trim();
        if (index === 0) return trimmed;
        if (/^(AND|OR|ON)$/i.test(trimmed.split(" ")[0])) {
          return "  " + trimmed;
        }
        return trimmed;
      })
      .join("\n");

    setSqlValue(formatted);
    onSqlChange?.(formatted);
  }

  async function handleCopySql() {
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(sqlValue);
      } else {
        const textarea = document.createElement("textarea");
        textarea.value = sqlValue;
        textarea.style.position = "fixed";
        textarea.style.left = "-9999px";
        document.body.appendChild(textarea);
        textarea.select();
        document.execCommand("copy");
        document.body.removeChild(textarea);
      }
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch (err) {
      toast.error("Failed to copy to clipboard");
    }
  }

  // Open column picker for table at cursor
  async function handleOpenColumnPicker() {
    if (!editorRef.current) return false;

    const view = editorRef.current;
    const pos = view.state.selection.main.head;
    const doc = view.state.doc.toString();

    // Find table name before cursor (look for catalog.namespace.table pattern)
    const textBefore = doc.slice(0, pos);

    // Match full table identifier: catalog.namespace.table
    const fullTableMatch = textBefore.match(/(\w+\.\w+\.\w+)\.?\s*$/);
    if (fullTableMatch) {
      const tableName = fullTableMatch[1];
      if (tableNames.includes(tableName)) {
        // Check if we already have the schema cached
        let schema = tableSchemas.get(tableName);

        if (!schema) {
          // Fetch the schema
          const parts = tableName.split(".");
          const result = await getFullTableInfo(parts[0], parts[1], parts[2]);
          if (result.data?.schema) {
            schema = result.data.schema.map((col) => ({ name: col.name, type: col.type }));
            setTableSchemas((prev) => {
              const next = new Map(prev);
              next.set(tableName, schema!);
              return next;
            });
          }
        }

        if (schema && schema.length > 0) {
          setColumnPickerTable(tableName);
          setColumnPickerColumns(schema);
          setColumnPickerOpen(true);
          return true;
        }
      }
    }

    return false;
  }

  // Insert selected columns at cursor position
  function handleInsertColumns(columnsText: string) {
    if (!editorRef.current) return;

    const view = editorRef.current;
    const pos = view.state.selection.main.head;

    view.dispatch({
      changes: { from: pos, to: pos, insert: columnsText },
      selection: { anchor: pos + columnsText.length },
    });

    // Update the SQL value state
    const newValue = view.state.doc.toString();
    setSqlValue(newValue);
    onSqlChange?.(newValue);
  }

  // Insert a field name into the SELECT clause at the current cursor position.
  // Returns true if the cursor was in a SELECT clause and the field was inserted.
  function insertFieldInSelect(fieldName: string): boolean {
    if (!editorRef.current) return false;

    const view = editorRef.current;
    const doc = view.state.doc.toString();
    const pos = view.state.selection.main.head;

    const { inSelect, selectEnd, fromPos } = isCursorInSelectClause(doc, pos);
    if (!inSelect) return false;

    // Get the select clause content to detect SELECT * pattern
    const clauseEnd = fromPos !== -1 ? fromPos : doc.length;
    const clauseContent = doc.slice(selectEnd, clauseEnd).trim();

    // Special case: if the select list is just *, replace it with the field name
    if (clauseContent === "*") {
      const starIdx = doc.indexOf("*", selectEnd);
      if (starIdx !== -1 && starIdx < clauseEnd) {
        view.dispatch({
          changes: { from: starIdx, to: starIdx + 1, insert: fieldName },
          selection: { anchor: starIdx + fieldName.length },
        });
        const newValue = view.state.doc.toString();
        setSqlValue(newValue);
        onSqlChange?.(newValue);
        view.focus();
        return true;
      }
    }

    // Determine comma handling based on text before cursor
    const textBeforeCursor = doc.slice(0, pos);
    const trimmedBefore = textBeforeCursor.replace(/\s+$/, "");
    const lastChar = trimmedBefore.length > 0 ? trimmedBefore[trimmedBefore.length - 1] : "";

    const isAfterKeyword =
      /\bSELECT$/i.test(trimmedBefore) || /\bDISTINCT$/i.test(trimmedBefore);
    const isAfterComma = lastChar === ",";

    let insertText: string;
    if (isAfterKeyword || isAfterComma || clauseContent === "") {
      const needsLeadingSpace = pos > 0 && !/\s/.test(doc[pos - 1]);
      insertText = (needsLeadingSpace ? " " : "") + fieldName;
    } else {
      // There's an existing field/expression before the cursor - add comma separator
      insertText = ", " + fieldName;
    }

    view.dispatch({
      changes: { from: pos, to: pos, insert: insertText },
      selection: { anchor: pos + insertText.length },
    });

    const newValue = view.state.doc.toString();
    setSqlValue(newValue);
    onSqlChange?.(newValue);
    view.focus();
    return true;
  }

  useImperativeHandle(ref, () => ({
    insertFieldInSelect,
    getCursorPosition: () => selectionRef.current,
    getEditorHeight: () => editorHeight,
    getViewMode: () => viewMode,
    getChartConfig: () => chartConfig,
  }));

  // Ref-based keymap handlers to avoid stale closures and unnecessary extension churn.
  // The keymap extension is created once; handlers always call the latest function via refs.
  const executeRef = useRef(handleExecute);
  executeRef.current = handleExecute;
  const formatRef = useRef(handleFormat);
  formatRef.current = handleFormat;
  const columnPickerRef = useRef(handleOpenColumnPicker);
  columnPickerRef.current = handleOpenColumnPicker;

  const customKeymap = useMemo(() => {
    return keymap.of([
      {
        key: "Ctrl-Enter",
        mac: "Cmd-Enter",
        run: () => {
          executeRef.current();
          return true;
        },
      },
      {
        key: "Ctrl-Shift-f",
        mac: "Cmd-Shift-f",
        run: () => {
          formatRef.current();
          return true;
        },
      },
      {
        key: "F5",
        run: () => {
          executeRef.current();
          return true;
        },
      },
      {
        key: "Ctrl-Shift-.",
        mac: "Cmd-Shift-.",
        run: () => {
          columnPickerRef.current();
          return true;
        },
      },
    ]);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Editor extensions
  const extensions = useMemo(() => [
    sql({ dialect: PostgreSQL }),
    customAutocompletion,
    customKeymap,
    selectionListener,
    EditorView.lineWrapping,
    createSqlLinter(300),  // Real-time SQL syntax validation with 300ms debounce
    lintGutter(),          // Gutter markers for lint errors
    EditorView.theme({
      "&": { fontSize: "14px" },
      ".cm-content": { fontFamily: "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" },
      ".cm-gutters": { minWidth: "40px" },
      "&.cm-focused": { outline: "none" },
      // Linting styles
      ".cm-lintRange-error": {
        backgroundImage: "none",
        textDecoration: "underline wavy #f7768e",
        textUnderlineOffset: "3px",
      },
      ".cm-lint-marker-error": {
        content: '""',
        width: "6px",
        height: "6px",
        borderRadius: "50%",
        backgroundColor: "#f7768e",
        display: "inline-block",
      },
      ".cm-tooltip-lint": {
        backgroundColor: "#1a1b26",
        border: "1px solid #3b4261",
        borderRadius: "4px",
        padding: "4px 8px",
        fontSize: "12px",
        color: "#a9b1d6",
      },
    }),
  ], [customAutocompletion, customKeymap, selectionListener]);

  return (
    <div className="flex flex-col flex-1 min-h-0">
      {/* Query Editor */}
      <Card className="py-2 gap-1">
        <CardHeader className="pb-1">
          <div className="flex items-center justify-between">
            <CardTitle className="text-base">SQL Query</CardTitle>
            <div className="flex gap-2">
              {onToggleRightPanel && (
                <>
                  <Button
                    variant={rightPanel === "history" ? "secondary" : "ghost"}
                    size="sm"
                    onClick={() => onToggleRightPanel("history")}
                    title="Query History"
                  >
                    <History className="h-4 w-4" />
                  </Button>
                  <Button
                    variant={rightPanel === "saved" ? "secondary" : "ghost"}
                    size="sm"
                    onClick={() => onToggleRightPanel("saved")}
                    title="Saved Queries"
                  >
                    <Bookmark className="h-4 w-4" />
                  </Button>
                  <div className="w-px h-6 bg-border mx-1" />
                </>
              )}
              <Button
                variant="outline"
                size="sm"
                onClick={handleFormat}
                disabled={!sqlValue.trim()}
                title="Format SQL (Ctrl+Shift+F)"
              >
                <Code2 className="h-4 w-4 mr-1" />
                Format
              </Button>
              <Button
                variant="outline"
                size="sm"
                onClick={handleCopySql}
                disabled={!sqlValue.trim()}
              >
                {copied ? (
                  <Check className="h-4 w-4 mr-1" />
                ) : (
                  <Copy className="h-4 w-4 mr-1" />
                )}
                {copied ? "Copied" : "Copy"}
              </Button>
              <div className="w-px h-6 bg-border mx-1" />
              <TooltipProvider>
                <div className="flex mr-1">
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => setQueryBackend("rest")}
                        className={`text-xs px-2 h-7 gap-1 rounded-r-none border ${
                          queryBackend === "rest"
                            ? "bg-blue-600 text-white hover:bg-blue-700 hover:text-white border-blue-600"
                            : "text-muted-foreground border-input"
                        }`}
                      >
                        <Cpu className="h-3 w-3" />
                        DuckDB
                      </Button>
                    </TooltipTrigger>
                    <TooltipContent side="bottom">
                      <p>Python + DuckDB backend</p>
                    </TooltipContent>
                  </Tooltip>
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => setQueryBackend("rust")}
                        className={`text-xs px-2 h-7 gap-1 rounded-l-none border-l-0 border ${
                          queryBackend === "rust"
                            ? "bg-orange-500 text-white hover:bg-orange-600 hover:text-white border-orange-500"
                            : "text-muted-foreground border-input"
                        }`}
                      >
                        <Zap className="h-3 w-3" />
                        DataFusion
                      </Button>
                    </TooltipTrigger>
                    <TooltipContent side="bottom">
                      <p>Rust + DataFusion backend (faster for large datasets)</p>
                    </TooltipContent>
                  </Tooltip>
                </div>
              </TooltipProvider>
              <Button
                variant="outline"
                size="sm"
                onClick={() => setExplainDialogOpen(true)}
                disabled={!sqlValue.trim()}
                title="Show Execution Plan"
              >
                <FileSearch className="h-4 w-4 mr-1" />
                Explain
              </Button>
              <ApiHintButton
                request={() => ({
                  method: "POST",
                  path: queryBackend === "rust" ? "/query" : "/query/sql",
                  server: queryBackend === "rust" ? "rust" : "python",
                  body: { sql: getExecutableSql() || sqlValue },
                  description: `Execute SQL via ${queryBackend === "rust" ? "DataFusion" : "DuckDB"}`,
                })}
              />
              <Button
                onClick={() => handleExecute()}
                disabled={!sqlValue.trim() || loading}
                size="sm"
              >
                {loading ? (
                  <>
                    <Loader2 className="h-4 w-4 mr-1 animate-spin" />
                    Running... {(elapsedTime / 1000).toFixed(1)}s
                  </>
                ) : (
                  <>
                    <Play className="h-4 w-4 mr-1" />
                    Execute
                  </>
                )}
              </Button>
            </div>
          </div>
        </CardHeader>
        <CardContent>
          <div className="border rounded-md overflow-hidden">
            <CodeMirror
              value={sqlValue}
              onChange={handleSqlChange}
              onCreateEditor={handleCreateEditor}
              extensions={extensions}
              theme={resolvedTheme === "tokyo-night" ? tokyoNight : resolvedTheme === "dark" ? oneDark : undefined}
              height={`${editorHeight}px`}
              placeholder="Enter SQL queries separated by ; ... (e.g., SELECT * FROM catalog.namespace.table;)"
              basicSetup={{
                lineNumbers: true,
                highlightActiveLineGutter: true,
                highlightActiveLine: true,
                foldGutter: false,
                dropCursor: true,
                allowMultipleSelections: true,
                indentOnInput: true,
                bracketMatching: true,
                closeBrackets: true,
                autocompletion: false, // We use our custom one
                rectangularSelection: true,
                crosshairCursor: false,
                highlightSelectionMatches: true,
                searchKeymap: true,
              }}
            />
          </div>
          <p className="text-[10px] text-muted-foreground/60 mt-1 leading-tight">
            <kbd className="px-0.5 bg-muted rounded">Ctrl+Enter</kbd> run, <kbd className="px-0.5 bg-muted rounded">Ctrl+Shift+F</kbd> format, <kbd className="px-0.5 bg-muted rounded">Ctrl+Space</kbd> autocomplete, <kbd className="px-0.5 bg-muted rounded">Ctrl+Shift+.</kbd> columns
          </p>
        </CardContent>
      </Card>

      {/* Resize Handle */}
      <div
        className="flex items-center justify-center py-1.5 cursor-row-resize shrink-0 group"
        onMouseDown={handleResizeStart}
      >
        <div className="w-10 h-1 rounded-full bg-border group-hover:bg-primary/50 transition-colors" />
      </div>

      {/* Error + Results */}
      <div className="flex-1 flex flex-col gap-3 min-h-0">
      {/* Error Alert */}
      {error && (
        <Alert variant="destructive">
          <AlertCircle className="h-4 w-4" />
          <AlertDescription className="font-mono text-xs whitespace-pre-wrap">{error}</AlertDescription>
        </Alert>
      )}

      {/* Results */}
      <ResultsPanel
        result={result}
        loading={loading}
        queryTime={queryTime}
        currentSql={currentSql}
        queryBackend={queryBackend}
        emptyMessage="Enter a SQL query and click Execute to see results"
        onCreateTable={result ? () => setCtasDialogOpen(true) : undefined}
        onCreateView={result ? () => setCreateViewDialogOpen(true) : undefined}
        onCreateDataset={result ? () => setDatasetWizardOpen(true) : undefined}
        viewMode={viewMode}
        chartConfig={chartConfig}
        onViewModeChange={setViewMode}
        onChartConfigChange={setChartConfig}
        onColumnAction={result ? handleColumnAction : undefined}
        onFilterValue={result ? handleFilterValue : undefined}
      />
      </div>

      {/* Create Table Dialog */}
      <CreateTableDialog
        open={ctasDialogOpen}
        onOpenChange={setCtasDialogOpen}
        sql={currentSql || sqlValue}
        result={result}
        onSuccess={(tableName, rowCount) => {
          logWorkload("query", "ctas_executed", {
            sql: (currentSql || sqlValue).substring(0, 100),
            target_table: tableName,
            rows: rowCount,
          });
        }}
      />

      {/* Training-dataset wizard: this query becomes the SQL spine; feature
          views are ASOF-joined onto it by the Feature Store build. */}
      <DatasetWizardDialog
        open={datasetWizardOpen}
        onOpenChange={setDatasetWizardOpen}
        initialSpineSql={currentSql || sqlValue}
        initialTimestampColumn={guessTimestampColumn(result?.schema)}
        initialSpineColumns={result?.schema}
        onSuccess={() => {
          toast.success(
            "Training dataset build started — track it under Features → Training Datasets"
          );
          logWorkload("query", "training_dataset_created", {
            sql: (currentSql || sqlValue).substring(0, 100),
          });
        }}
      />

      {/* Create View Dialog */}
      <CreateViewDialog
        open={createViewDialogOpen}
        onOpenChange={setCreateViewDialogOpen}
        sql={currentSql || sqlValue}
        onSuccess={(viewName, identifier) => {
          logWorkload("query", "view_created", {
            sql: (currentSql || sqlValue).substring(0, 100),
            view_name: viewName,
            identifier,
          });
        }}
      />

      {/* Column Picker Dialog */}
      <SelectFieldsDialog
        open={columnPickerOpen}
        onOpenChange={setColumnPickerOpen}
        tableName={columnPickerTable || ""}
        columns={columnPickerColumns}
        onInsert={handleInsertColumns}
        mode="columns-only"
      />

      {/* Explain Dialog */}
      <ExplainDialog
        open={explainDialogOpen}
        onOpenChange={setExplainDialogOpen}
        sql={currentSql || sqlValue}
        backend={queryBackend}
      />
    </div>
  );
});

// Export the insertTableRef method for external use
// Table names use standard SQL format: catalog.namespace.table
export function createSqlWithTable(currentSql: string, tableName: string): string {
  if (!currentSql.trim()) {
    return `SELECT *\nFROM ${tableName}\nLIMIT 1000`;
  }
  return currentSql + tableName;
}
