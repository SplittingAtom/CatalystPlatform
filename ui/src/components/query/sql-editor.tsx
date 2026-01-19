"use client";

import { useState, useEffect, useRef, useMemo } from "react";
import { Play, AlertCircle, Copy, Check, Code2, History, Bookmark } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { executeSql, QueryResult, logWorkload, getCatalogTree } from "@/lib/api";
import { ResultsPanel } from "./results-panel";
import { addToQueryHistory } from "./query-history";
import CodeMirror, { keymap, ViewUpdate } from "@uiw/react-codemirror";
import { sql, PostgreSQL } from "@codemirror/lang-sql";
import { autocompletion, CompletionContext, CompletionResult } from "@codemirror/autocomplete";
import { EditorView } from "@codemirror/view";
import { oneDark } from "@codemirror/theme-one-dark";
import { tokyoNight } from "./tokyo-night-theme";
import { useTheme } from "next-themes";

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
  const [sqlValue, setSqlValue] = useState(initialSql);
  const [result, setResult] = useState<QueryResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [queryTime, setQueryTime] = useState<number | null>(null);
  const [copied, setCopied] = useState(false);
  const [tableNames, setTableNames] = useState<string[]>([]);
  const { resolvedTheme } = useTheme();
  const editorRef = useRef<EditorView | null>(null);

  // Sync with parent
  useEffect(() => {
    if (initialSql !== sqlValue) {
      setSqlValue(initialSql);
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialSql]);

  // Load table names for autocomplete
  useEffect(() => {
    async function loadTables() {
      const result = await getCatalogTree();
      if (result.data) {
        const names: string[] = [];
        for (const [domain, domainData] of Object.entries(result.data.tree)) {
          for (const [database, dbData] of Object.entries(domainData.databases)) {
            for (const table of dbData.tables) {
              // Use DuckDB schema.table format: domain_database.table
              names.push(`${domain}_${database}.${table}`);
            }
          }
        }
        setTableNames(names);
      }
    }
    loadTables();
  }, []);

  // Custom autocomplete function
  const customAutocompletion = useMemo(() => {
    return autocompletion({
      override: [
        (context: CompletionContext): CompletionResult | null => {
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
  }, [tableNames]);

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

    const startTime = Date.now();
    const response = await executeSql(sqlValue);
    const endTime = Date.now();
    const durationMs = endTime - startTime;

    if (response.error) {
      setError(response.error);
      setResult(null);
      logWorkload("query", "query_failed", {
        sql: sqlValue.substring(0, 100),
        error: response.error,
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
    await navigator.clipboard.writeText(sqlValue);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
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
    ]);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sqlValue]);

  // Editor extensions
  const extensions = useMemo(() => [
    sql({ dialect: PostgreSQL }),
    customAutocompletion,
    customKeymap,
    EditorView.lineWrapping,
    EditorView.theme({
      "&": { fontSize: "14px" },
      ".cm-content": { fontFamily: "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" },
      ".cm-gutters": { minWidth: "40px" },
      "&.cm-focused": { outline: "none" },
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
              <Button
                onClick={handleExecute}
                disabled={!sqlValue.trim() || loading}
                size="sm"
              >
                <Play className="h-4 w-4 mr-1" />
                {loading ? "Running..." : "Execute"}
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
              placeholder="Enter SQL query... (tables: schema.table, e.g., baseball_bronze.batting)"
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
            <kbd className="px-1 py-0.5 bg-muted rounded text-[10px]">Ctrl+Space</kbd> for autocomplete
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
        emptyMessage="Enter a SQL query and click Execute to see results"
      />
    </div>
  );
}

// Export the insertTableRef method for external use
// Converts Iceberg table name (domain.database.table) to DuckDB format (domain_database.table)
export function createSqlWithTable(currentSql: string, tableName: string): string {
  // Convert domain.database.table -> domain_database.table
  const parts = tableName.split(".");
  const sqlName = parts.length === 3
    ? `${parts[0]}_${parts[1]}.${parts[2]}`
    : tableName.replace(/\./g, "_");
  if (!currentSql.trim()) {
    return `SELECT *\nFROM ${sqlName}\nLIMIT 1000`;
  }
  return currentSql + sqlName;
}
