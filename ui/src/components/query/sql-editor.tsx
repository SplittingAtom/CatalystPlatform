"use client";

import { useState } from "react";
import { Play, Download, AlertCircle, Copy, Check } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { executeSql, QueryResult, logWorkload } from "@/lib/api";

interface SqlEditorProps {
  initialSql?: string;
  onSqlChange?: (sql: string) => void;
}

export function SqlEditor({ initialSql = "", onSqlChange }: SqlEditorProps) {
  const [sql, setSql] = useState(initialSql);
  const [result, setResult] = useState<QueryResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [queryTime, setQueryTime] = useState<number | null>(null);
  const [copied, setCopied] = useState(false);

  function handleSqlChange(value: string) {
    setSql(value);
    onSqlChange?.(value);
  }

  async function handleExecute() {
    if (!sql.trim()) return;

    setLoading(true);
    setError(null);
    setQueryTime(null);

    const startTime = Date.now();
    const response = await executeSql(sql);
    const endTime = Date.now();

    if (response.error) {
      setError(response.error);
      setResult(null);
      logWorkload("query", "query_failed", {
        sql: sql.substring(0, 100),
        error: response.error,
      });
    } else if (response.data) {
      setResult(response.data);
      setQueryTime(endTime - startTime);
      logWorkload("query", "query_executed", {
        sql: sql.substring(0, 100),
        rows: response.data.row_count,
        duration_ms: endTime - startTime,
      });
    }

    setLoading(false);
  }

  function handleExportCSV() {
    if (!result) return;

    const headers = result.schema.map((col) => col.name);
    const rows = [];

    const numRows = result.data[headers[0]]?.length || 0;
    for (let i = 0; i < numRows; i++) {
      const row = headers.map((col) => {
        const val = result.data[col]?.[i];
        if (val === null || val === undefined) return "";
        const str = String(val);
        if (str.includes(",") || str.includes('"') || str.includes("\n")) {
          return `"${str.replace(/"/g, '""')}"`;
        }
        return str;
      });
      rows.push(row.join(","));
    }

    const csv = [headers.join(","), ...rows].join("\n");
    const blob = new Blob([csv], { type: "text/csv" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "query_result.csv";
    a.click();
    URL.revokeObjectURL(url);
  }

  async function handleCopySql() {
    await navigator.clipboard.writeText(sql);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  }

  // Insert table reference at cursor position
  function insertTableRef(tableName: string) {
    const sqlName = tableName.replace(/\./g, "_");
    handleSqlChange(sql + sqlName);
  }

  return (
    <div className="flex flex-col gap-4 h-full">
      {/* Query Editor */}
      <Card>
        <CardHeader className="pb-3">
          <div className="flex items-center justify-between">
            <CardTitle className="text-base">SQL Query</CardTitle>
            <div className="flex gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={handleCopySql}
                disabled={!sql.trim()}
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
                disabled={!sql.trim() || loading}
                size="sm"
              >
                <Play className="h-4 w-4 mr-1" />
                {loading ? "Running..." : "Execute"}
              </Button>
              {result && (
                <Button variant="outline" size="sm" onClick={handleExportCSV}>
                  <Download className="h-4 w-4 mr-1" />
                  Export CSV
                </Button>
              )}
            </div>
          </div>
        </CardHeader>
        <CardContent>
          <Textarea
            placeholder="Enter SQL query... (table names use underscores, e.g., domain_database_table)"
            value={sql}
            onChange={(e) => handleSqlChange(e.target.value)}
            className="font-mono text-sm min-h-24"
            onKeyDown={(e) => {
              if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
                handleExecute();
              }
            }}
          />
          <p className="text-xs text-muted-foreground mt-2">
            Press Ctrl+Enter to execute. Table names are converted to underscore
            format (e.g., sales.bronze.orders → sales_bronze_orders)
          </p>
        </CardContent>
      </Card>

      {/* Results */}
      <Card className="flex-1 flex flex-col overflow-hidden">
        <CardHeader className="pb-3 flex-shrink-0">
          <div className="flex items-center justify-between">
            <CardTitle className="text-base">Results</CardTitle>
            {result && (
              <div className="flex items-center gap-3 text-sm text-muted-foreground">
                <span>{result.row_count} rows</span>
                {queryTime !== null && <span>{queryTime}ms</span>}
              </div>
            )}
          </div>
        </CardHeader>
        <CardContent className="flex-1 overflow-hidden">
          {error && (
            <Alert variant="destructive" className="mb-4">
              <AlertCircle className="h-4 w-4" />
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}

          {loading ? (
            <div className="text-center py-8 text-muted-foreground">
              Executing query...
            </div>
          ) : result ? (
            <ScrollArea className="h-full">
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b">
                      {result.schema.map((col) => (
                        <th
                          key={col.name}
                          className="px-3 py-2 text-left font-medium whitespace-nowrap"
                        >
                          {col.name}
                          <Badge variant="outline" className="ml-2 text-xs">
                            {col.type}
                          </Badge>
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {result.schema[0] &&
                      result.data[result.schema[0].name]?.map((_, rowIdx) => (
                        <tr key={rowIdx} className="border-b">
                          {result.schema.map((col) => (
                            <td
                              key={col.name}
                              className="px-3 py-2 font-mono text-xs whitespace-nowrap"
                            >
                              {String(result.data[col.name]?.[rowIdx] ?? "")}
                            </td>
                          ))}
                        </tr>
                      ))}
                  </tbody>
                </table>
              </div>
            </ScrollArea>
          ) : (
            <div className="text-center py-8 text-muted-foreground">
              Enter a SQL query and click Execute to see results
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

// Export the insertTableRef method for external use
export function createSqlWithTable(currentSql: string, tableName: string): string {
  const sqlName = tableName.replace(/\./g, "_");
  return currentSql + sqlName;
}
