"use client";

import { useState, useEffect, useRef, useMemo } from "react";
import { Play, AlertCircle, Copy, Check, Code2, History, Bookmark, Loader2, Cpu, Zap, FileSearch } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { toast } from "sonner";
import { executeSql, executeSqlViaRust, executeSqlPaginated, QueryResult, PaginatedQueryResult, logWorkload, getCatalogTree, getFullTableInfo } from "@/lib/api";
import { listViews } from "@/lib/views-api";
import { useAuth } from "@/components/auth/auth-provider";
import { ResultsPanel } from "./results-panel";
import { CreateTableDialog } from "./create-table-dialog";
import { CreateViewDialog } from "./create-view-dialog";
import { SelectFieldsDialog } from "./select-fields-dialog";
import { ExplainDialog } from "./explain-dialog";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { addToQueryHistory } from "./query-history";
import CodeMirror, { keymap, ViewUpdate } from "@uiw/react-codemirror";
import { sql, PostgreSQL } from "@codemirror/lang-sql";
import { autocompletion, CompletionContext, CompletionResult } from "@codemirror/autocomplete";
import { EditorView } from "@codemirror/view";
import { oneDark } from "@codemirror/theme-one-dark";
import { tokyoNight } from "./tokyo-night-theme";
import { createSqlLinter, lintGutter } from "@/lib/sql-linter";
import { useTheme } from "next-themes";
import { ApiHintButton } from "@/components/shared/api-hint";

type RightPanel = "history" | "saved" | null;

interface SqlEditorProps {
  initialSql?: string;
  onSqlChange?: (sql: string) => void;
  rightPanel?: RightPanel;
  onToggleRightPanel?: (panel: RightPanel) => void;
}

// SQL keywords for autocomplete
const SQL_KEYWORDS = [
  "SELECT", "FROM", "WHERE", "JOIN", "LEFT", "RIGHT", "INNER", "OUTER", "FULL",
  "ON", "AND", "OR", "NOT", "IN", "LIKE", "BETWEEN", "IS", "NULL", "AS",
  "ORDER", "BY", "ASC", "DESC", "GROUP", "HAVING", "LIMIT", "OFFSET",
  "UNION", "ALL", "DISTINCT", "COUNT", "SUM", "AVG", "MIN", "MAX",
  "INSERT", "INTO", "VALUES", "UPDATE", "SET", "DELETE", "CREATE", "TABLE",
  "ALTER", "DROP", "INDEX", "VIEW", "CASE", "WHEN", "THEN", "ELSE", "END",
  "CAST", "COALESCE", "NULLIF", "EXISTS", "ANY", "SOME", "TRUE", "FALSE",
];

export function SqlEditor({ initialSql = "", onSqlChange, rightPanel, onToggleRightPanel }: SqlEditorProps) {
  const { user, isLoading: authLoading } = useAuth();
  const [sqlValue, setSqlValue] = useState(initialSql);
  const [result, setResult] = useState<PaginatedQueryResult | QueryResult | null>(null);
  const [currentSql, setCurrentSql] = useState<string>("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [queryTime, setQueryTime] = useState<number | null>(null);
  const [copied, setCopied] = useState(false);
  const [tableNames, setTableNames] = useState<string[]>([]);
  const [tableSchemas, setTableSchemas] = useState<Map<string, Array<{ name: string; type: string }>>>(new Map());
  const [loadingSchemas, setLoadingSchemas] = useState<Set<string>>(new Set());
  const [elapsedTime, setElapsedTime] = useState<number>(0);
  const [ctasDialogOpen, setCtasDialogOpen] = useState(false);
  const [createViewDialogOpen, setCreateViewDialogOpen] = useState(false);
  const [explainDialogOpen, setExplainDialogOpen] = useState(false);
  const [queryBackend, setQueryBackend] = useState<"rest" | "rust">("rest");
  const [columnPickerOpen, setColumnPickerOpen] = useState(false);
  const [columnPickerTable, setColumnPickerTable] = useState<string | null>(null);
  const [columnPickerColumns, setColumnPickerColumns] = useState<Array<{ name: string; type: string }>>([]);
  const timerRef = useRef<NodeJS.Timeout | null>(null);
  const { resolvedTheme } = useTheme();
  const editorRef = useRef<EditorView | null>(null);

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

  // Load table and view names for autocomplete - reload when auth state changes
  useEffect(() => {
    if (authLoading) return;

    async function loadTablesAndViews() {
      // Load tables and views in parallel
      const [treeResult, viewsResult] = await Promise.all([
        getCatalogTree(),
        listViews({ limit: 1000 })
      ]);

      const names: string[] = [];

      // Add tables
      if (treeResult.data) {
        for (const [catalog, catalogData] of Object.entries(treeResult.data.tree)) {
          for (const [namespace, nsData] of Object.entries(catalogData.namespaces)) {
            for (const table of nsData.tables) {
              // Use standard Iceberg format: catalog.namespace.table
              names.push(`${catalog}.${namespace}.${table}`);
            }
          }
        }
      }

      // Add views
      if (viewsResult.data?.views) {
        for (const view of viewsResult.data.views) {
          // Use same format: catalog.namespace.view_name
          names.push(`${view.catalog}.${view.namespace}.${view.name}`);
        }
      }

      setTableNames(names);
    }
    loadTablesAndViews();
  }, [user?.id, authLoading]);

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
  };

  // Check if text before cursor matches a known table followed by a dot
  const findTableBeforeDot = (doc: string, pos: number): string | null => {
    // Look backwards from cursor position to find table.column pattern
    // Match patterns like: baseball.bronze.batting. or t.column where t is an alias
    const textBefore = doc.slice(0, pos);

    // Match full table identifier followed by dot: catalog.namespace.table.
    const fullTableMatch = textBefore.match(/(\w+\.\w+\.\w+)\.(\w*)$/);
    if (fullTableMatch) {
      const tableName = fullTableMatch[1];
      if (tableNames.includes(tableName)) {
        return tableName;
      }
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

          // Check for column completion (after table.)
          const tableName = findTableBeforeDot(doc, pos);
          if (tableName) {
            // Trigger schema fetch if not cached
            if (!tableSchemas.has(tableName) && !loadingSchemas.has(tableName)) {
              fetchTableSchema(tableName);
            }

            const schema = tableSchemas.get(tableName);
            if (schema && schema.length > 0) {
              // Match the partial column name after the dot
              const columnWord = context.matchBefore(/\w*/);
              const from = columnWord ? columnWord.from : pos;
              const partialColumn = columnWord ? columnWord.text : "";

              const columnOptions = schema.map((col) => ({
                label: col.name,
                type: "property" as const,
                detail: col.type,
                boost: col.name.toLowerCase().startsWith(partialColumn.toLowerCase()) ? 3 : 0,
              }));

              return {
                from,
                options: columnOptions,
                validFor: /^\w*$/,
              };
            }

            // Schema loading or not found - return null to avoid blocking
            if (loadingSchemas.has(tableName)) {
              return null;
            }
          }

          // Default: keyword and table completion
          const word = context.matchBefore(/\w*/);
          if (!word || (word.from === word.to && !context.explicit)) {
            return null;
          }

          const options = [
            // SQL keywords
            ...SQL_KEYWORDS.map((kw) => ({
              label: kw,
              type: "keyword" as const,
              boost: kw.toUpperCase().startsWith(word.text.toUpperCase()) ? 2 : 0,
            })),
            // Table names
            ...tableNames.map((name) => ({
              label: name,
              type: "class" as const,
              detail: "table",
              boost: name.toLowerCase().startsWith(word.text.toLowerCase()) ? 3 : 0,
            })),
          ];

          return {
            from: word.from,
            options,
            validFor: /^\w*$/,
          };
        },
      ],
    });
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tableNames, tableSchemas, loadingSchemas]);

  function handleSqlChange(value: string, viewUpdate: ViewUpdate) {
    setSqlValue(value);
    onSqlChange?.(value);
    editorRef.current = viewUpdate.view;
  }

  async function handleExecute() {
    if (!sqlValue.trim()) return;

    setLoading(true);
    setError(null);
    setQueryTime(null);
    setCurrentSql(sqlValue);

    const startTime = Date.now();
    // Execute via selected backend
    // DuckDB uses paginated API; Rust uses existing non-paginated API
    const response = queryBackend === "rust"
      ? await executeSqlViaRust(sqlValue)
      : await executeSqlPaginated(sqlValue, 100, 0);
    const endTime = Date.now();
    const durationMs = endTime - startTime;

    if (response.error) {
      setError(response.error);
      setResult(null);
      setCurrentSql("");
      logWorkload("query", "query_failed", {
        sql: sqlValue.substring(0, 100),
        error: response.error,
        backend: queryBackend,
      });
      // Add to history even on error
      addToQueryHistory({
        sql: sqlValue,
        executedAt: new Date().toISOString(),
        rowCount: null,
        durationMs: durationMs,
        status: "error",
        errorMessage: response.error,
      });
    } else if (response.data) {
      setResult(response.data);
      setQueryTime(durationMs);
      logWorkload("query", "query_executed", {
        sql: sqlValue.substring(0, 100),
        rows: response.data.row_count,
        duration_ms: durationMs,
        backend: queryBackend,
      });
      // Add to history on success
      addToQueryHistory({
        sql: sqlValue,
        executedAt: new Date().toISOString(),
        rowCount: response.data.row_count,
        durationMs: durationMs,
        status: "success",
      });
    }

    setLoading(false);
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

  // Custom keymap for execute
  const customKeymap = useMemo(() => {
    return keymap.of([
      {
        key: "Ctrl-Enter",
        mac: "Cmd-Enter",
        run: () => {
          handleExecute();
          return true;
        },
      },
      {
        key: "Ctrl-Shift-f",
        mac: "Cmd-Shift-f",
        run: () => {
          handleFormat();
          return true;
        },
      },
      {
        key: "F5",
        run: () => {
          handleExecute();
          return true;
        },
      },
      {
        key: "Ctrl-Shift-.",
        mac: "Cmd-Shift-.",
        run: () => {
          handleOpenColumnPicker();
          return true;
        },
      },
    ]);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sqlValue, tableNames, tableSchemas]);

  // Editor extensions
  const extensions = useMemo(() => [
    sql({ dialect: PostgreSQL }),
    customAutocompletion,
    customKeymap,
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
  ], [customAutocompletion, customKeymap]);

  return (
    <div className="flex flex-col gap-4 flex-1 min-h-0">
      {/* Query Editor */}
      <Card>
        <CardHeader className="pb-3">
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
                  body: { sql: sqlValue },
                  description: `Execute SQL via ${queryBackend === "rust" ? "DataFusion" : "DuckDB"}`,
                })}
              />
              <Button
                onClick={handleExecute}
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
              extensions={extensions}
              theme={resolvedTheme === "tokyo-night" ? tokyoNight : resolvedTheme === "dark" ? oneDark : undefined}
              height="200px"
              placeholder="Enter SQL query... (e.g., SELECT * FROM baseball.bronze.batting)"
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
          <p className="text-xs text-muted-foreground mt-2">
            Press <kbd className="px-1 py-0.5 bg-muted rounded text-[10px]">Ctrl+Enter</kbd> to execute,{" "}
            <kbd className="px-1 py-0.5 bg-muted rounded text-[10px]">Ctrl+Shift+F</kbd> to format,{" "}
            <kbd className="px-1 py-0.5 bg-muted rounded text-[10px]">Ctrl+Space</kbd> for autocomplete,{" "}
            <kbd className="px-1 py-0.5 bg-muted rounded text-[10px]">Ctrl+Shift+.</kbd> for column picker
          </p>
        </CardContent>
      </Card>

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
      />

      {/* Create Table Dialog */}
      <CreateTableDialog
        open={ctasDialogOpen}
        onOpenChange={setCtasDialogOpen}
        sql={sqlValue}
        result={result}
        onSuccess={(tableName, rowCount) => {
          logWorkload("query", "ctas_executed", {
            sql: sqlValue.substring(0, 100),
            target_table: tableName,
            rows: rowCount,
          });
        }}
      />

      {/* Create View Dialog */}
      <CreateViewDialog
        open={createViewDialogOpen}
        onOpenChange={setCreateViewDialogOpen}
        sql={sqlValue}
        onSuccess={(viewName, identifier) => {
          logWorkload("query", "view_created", {
            sql: sqlValue.substring(0, 100),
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
        sql={sqlValue}
        backend={queryBackend}
      />
    </div>
  );
}

// Export the insertTableRef method for external use
// Table names use standard SQL format: catalog.namespace.table
export function createSqlWithTable(currentSql: string, tableName: string): string {
  if (!currentSql.trim()) {
    return `SELECT *\nFROM ${tableName}\nLIMIT 1000`;
  }
  return currentSql + tableName;
}
