"use client";

import { useState, useEffect } from "react";
import { Search, Play, Download, AlertCircle } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { getTables, executeSql, QueryResult, logWorkload } from "@/lib/api";

export function QueryTab() {
  const [tables, setTables] = useState<string[]>([]);
  const [sql, setSql] = useState("");
  const [result, setResult] = useState<QueryResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [queryTime, setQueryTime] = useState<number | null>(null);

  useEffect(() => {
    loadTables();
  }, []);

  async function loadTables() {
    const result = await getTables();
    if (result.data) {
      setTables(result.data.tables);
    }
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
      logWorkload("query", "query_failed", { sql: sql.substring(0, 100), error: response.error });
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
        // Escape quotes and wrap in quotes if contains comma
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

  function insertTableRef(table: string) {
    // Replace dots with underscores for SQL compatibility
    const sqlName = table.replace(/\./g, "_");
    setSql((prev) => prev + sqlName);
  }

  return (
    <div className="flex gap-6 h-full">
      {/* Tables List */}
      <Card className="w-64 flex-shrink-0 flex flex-col">
        <CardHeader className="flex-shrink-0">
          <CardTitle className="text-base">Tables</CardTitle>
          <CardDescription className="text-xs">Click to insert table reference</CardDescription>
        </CardHeader>
        <CardContent className="flex-1 overflow-hidden">
          <ScrollArea className="h-full">
            {tables.length === 0 ? (
              <p className="text-sm text-muted-foreground">No tables available</p>
            ) : (
              <div className="space-y-1">
                {tables.map((table) => (
                  <button
                    key={table}
                    onClick={() => insertTableRef(table)}
                    className="w-full text-left px-2 py-1.5 text-sm rounded hover:bg-accent truncate"
                  >
                    {table}
                  </button>
                ))}
              </div>
            )}
          </ScrollArea>
        </CardContent>
      </Card>

      {/* Query Editor and Results */}
      <div className="flex-1 flex flex-col gap-4">
        {/* Query Editor */}
        <Card>
          <CardHeader className="pb-3">
            <div className="flex items-center justify-between">
              <CardTitle className="flex items-center gap-2">
                <Search className="h-5 w-5" />
                SQL Query
              </CardTitle>
              <div className="flex gap-2">
                <Button onClick={handleExecute} disabled={!sql.trim() || loading} size="sm">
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
              onChange={(e) => setSql(e.target.value)}
              className="font-mono text-sm min-h-24"
              onKeyDown={(e) => {
                if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
                  handleExecute();
                }
              }}
            />
            <p className="text-xs text-muted-foreground mt-2">
              Press Ctrl+Enter to execute. Table names are converted to underscore format (e.g.,
              sales.bronze.orders → sales_bronze_orders)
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
              <div className="text-center py-8 text-muted-foreground">Executing query...</div>
            ) : result ? (
              <ScrollArea className="h-full">
                <div className="overflow-x-auto">
                  <table className="w-full text-sm">
                    <thead>
                      <tr className="border-b">
                        {result.schema.map((col) => (
                          <th key={col.name} className="px-3 py-2 text-left font-medium whitespace-nowrap">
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
                              <td key={col.name} className="px-3 py-2 font-mono text-xs whitespace-nowrap">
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
    </div>
  );
}
