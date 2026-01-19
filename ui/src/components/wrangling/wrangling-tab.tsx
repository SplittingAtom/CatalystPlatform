"use client";

import { useState, useEffect } from "react";
import { Wand2, Play, Undo2, RotateCcw, Save, Code, LayoutGrid, List } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  getTables,
  startSession,
  executeOperations,
  undoOperation,
  resetSession,
  generateCode,
  Operation,
  logWorkload,
} from "@/lib/api";
import { VisualPipeline } from "./visual-pipeline";

type WranglingMode = "visual" | "classic";

export function WranglingTab() {
  const [mode, setMode] = useState<WranglingMode>("visual");
  const [tables, setTables] = useState<string[]>([]);
  const [selectedTable, setSelectedTable] = useState("");
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [schema, setSchema] = useState<Array<{ name: string; dtype: string }>>([]);
  const [data, setData] = useState<Record<string, unknown[]>>({});
  const [rowCount, setRowCount] = useState(0);
  const [operations, setOperations] = useState<Operation[]>([]);
  const [canUndo, setCanUndo] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [code, setCode] = useState<string>("");
  const [showCode, setShowCode] = useState(false);

  // Filter operation state
  const [filterColumn, setFilterColumn] = useState("");
  const [filterOperator, setFilterOperator] = useState("eq");
  const [filterValue, setFilterValue] = useState("");

  useEffect(() => {
    loadTables();
  }, []);

  async function loadTables() {
    const result = await getTables();
    if (result.data) {
      setTables(result.data.tables);
    }
  }

  async function handleStartSession() {
    if (!selectedTable) return;

    setLoading(true);
    setError(null);

    const result = await startSession(selectedTable);

    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      setSessionId(result.data.session_id);
      setSchema(result.data.schema);
      setData(result.data.data || {});
      setRowCount(result.data.row_count);
      setOperations([]);
      setCanUndo(false);
      logWorkload("wrangling", "session_started", { table: selectedTable, rows: result.data.row_count });
    }

    setLoading(false);
  }

  async function handleAddFilter() {
    if (!sessionId || !filterColumn) return;

    const newOp: Operation = {
      type: "filter",
      config: {
        column: filterColumn,
        operator: filterOperator,
        value: filterValue,
      },
      enabled: true,
    };

    setLoading(true);
    const result = await executeOperations(sessionId, [newOp], false);

    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      setSchema(result.data.schema);
      setData(result.data.data || {});
      setRowCount(result.data.row_count);
      setOperations([...operations, newOp]);
      setCanUndo(true);
      setFilterColumn("");
      setFilterValue("");
      logWorkload("wrangling", "filter_applied", {
        column: filterColumn,
        operator: filterOperator,
        value: filterValue,
        result_rows: result.data.row_count,
      });
    }

    setLoading(false);
  }

  async function handleUndo() {
    if (!sessionId) return;

    setLoading(true);
    const result = await undoOperation(sessionId);

    if (result.data?.success) {
      setSchema(result.data.schema || []);
      setData(result.data.data || {});
      setRowCount(result.data.row_count || 0);
      setCanUndo(result.data.can_undo || false);
      if (operations.length > 0) {
        setOperations(operations.slice(0, -1));
      }
      logWorkload("wrangling", "undo", { remaining_operations: operations.length - 1 });
    }

    setLoading(false);
  }

  async function handleReset() {
    if (!sessionId) return;

    setLoading(true);
    const result = await resetSession(sessionId);

    if (result.data?.success) {
      setSchema(result.data.schema);
      setData(result.data.data || {});
      setRowCount(result.data.row_count);
      setOperations([]);
      setCanUndo(false);
      logWorkload("wrangling", "reset", { rows: result.data.row_count });
    }

    setLoading(false);
  }

  async function handleShowCode() {
    if (!sessionId) return;

    const result = await generateCode(sessionId, operations);
    if (result.data) {
      setCode(result.data.code);
      setShowCode(true);
    }
  }

  // Handle session change from visual pipeline
  function handleVisualSessionChange(newSessionId: string | null) {
    setSessionId(newSessionId);
  }

  return (
    <div className="h-full flex flex-col">
      {/* Mode toggle */}
      <div className="flex items-center justify-between px-4 py-2 border-b bg-card">
        <div className="flex items-center gap-2">
          <Wand2 className="h-5 w-5" />
          <span className="font-medium">Data Wrangling</span>
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant={mode === "visual" ? "default" : "ghost"}
            size="sm"
            onClick={() => setMode("visual")}
          >
            <LayoutGrid className="h-4 w-4 mr-1" />
            Visual
          </Button>
          <Button
            variant={mode === "classic" ? "default" : "ghost"}
            size="sm"
            onClick={() => setMode("classic")}
          >
            <List className="h-4 w-4 mr-1" />
            Classic
          </Button>
        </div>
      </div>

      {/* Content */}
      <div className="flex-1 overflow-hidden">
        {mode === "visual" ? (
          <VisualPipeline
            onSessionChange={handleVisualSessionChange}
          />
        ) : (
          <ClassicWrangling
            tables={tables}
            selectedTable={selectedTable}
            setSelectedTable={setSelectedTable}
            sessionId={sessionId}
            schema={schema}
            data={data}
            rowCount={rowCount}
            operations={operations}
            canUndo={canUndo}
            loading={loading}
            error={error}
            code={code}
            showCode={showCode}
            setShowCode={setShowCode}
            filterColumn={filterColumn}
            setFilterColumn={setFilterColumn}
            filterOperator={filterOperator}
            setFilterOperator={setFilterOperator}
            filterValue={filterValue}
            setFilterValue={setFilterValue}
            onStartSession={handleStartSession}
            onAddFilter={handleAddFilter}
            onUndo={handleUndo}
            onReset={handleReset}
            onShowCode={handleShowCode}
          />
        )}
      </div>
    </div>
  );
}

// ============================================================================
// Classic Wrangling Component (original form-based interface)
// ============================================================================

interface ClassicWranglingProps {
  tables: string[];
  selectedTable: string;
  setSelectedTable: (table: string) => void;
  sessionId: string | null;
  schema: Array<{ name: string; dtype: string }>;
  data: Record<string, unknown[]>;
  rowCount: number;
  operations: Operation[];
  canUndo: boolean;
  loading: boolean;
  error: string | null;
  code: string;
  showCode: boolean;
  setShowCode: (show: boolean) => void;
  filterColumn: string;
  setFilterColumn: (column: string) => void;
  filterOperator: string;
  setFilterOperator: (operator: string) => void;
  filterValue: string;
  setFilterValue: (value: string) => void;
  onStartSession: () => void;
  onAddFilter: () => void;
  onUndo: () => void;
  onReset: () => void;
  onShowCode: () => void;
}

function ClassicWrangling({
  tables,
  selectedTable,
  setSelectedTable,
  sessionId,
  schema,
  data,
  rowCount,
  operations,
  canUndo,
  loading,
  error,
  code,
  showCode,
  setShowCode,
  filterColumn,
  setFilterColumn,
  filterOperator,
  setFilterOperator,
  filterValue,
  setFilterValue,
  onStartSession,
  onAddFilter,
  onUndo,
  onReset,
  onShowCode,
}: ClassicWranglingProps) {
  return (
    <div className="flex gap-6 h-full p-4">
      {/* Controls */}
      <Card className="w-80 flex-shrink-0 flex flex-col">
        <CardHeader className="flex-shrink-0">
          <CardTitle className="flex items-center gap-2">
            <Wand2 className="h-5 w-5" />
            Classic Mode
          </CardTitle>
          <CardDescription>Transform your data with Polars operations</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4 flex-1 overflow-auto">
          {/* Table Selection */}
          <div>
            <label className="text-sm font-medium">Source Table</label>
            <select
              className="w-full mt-1 p-2 border rounded-md bg-background"
              value={selectedTable}
              onChange={(e) => setSelectedTable(e.target.value)}
            >
              <option value="">Select a table...</option>
              {tables.map((table) => (
                <option key={table} value={table}>
                  {table}
                </option>
              ))}
            </select>
          </div>

          <Button onClick={onStartSession} disabled={!selectedTable || loading} className="w-full">
            <Play className="h-4 w-4 mr-2" />
            Start Session
          </Button>

          {sessionId && (
            <>
              <div className="border-t pt-4">
                <h4 className="font-medium mb-2">Add Filter</h4>
                <div className="space-y-2">
                  <select
                    className="w-full p-2 border rounded-md bg-background"
                    value={filterColumn}
                    onChange={(e) => setFilterColumn(e.target.value)}
                  >
                    <option value="">Select column...</option>
                    {schema.map((col) => (
                      <option key={col.name} value={col.name}>
                        {col.name}
                      </option>
                    ))}
                  </select>
                  <select
                    className="w-full p-2 border rounded-md bg-background"
                    value={filterOperator}
                    onChange={(e) => setFilterOperator(e.target.value)}
                  >
                    <option value="eq">equals (=)</option>
                    <option value="ne">not equals (!=)</option>
                    <option value="gt">greater than (&gt;)</option>
                    <option value="lt">less than (&lt;)</option>
                    <option value="contains">contains</option>
                    <option value="is_null">is null</option>
                    <option value="is_not_null">is not null</option>
                  </select>
                  <Input
                    placeholder="Value"
                    value={filterValue}
                    onChange={(e) => setFilterValue(e.target.value)}
                  />
                  <Button onClick={onAddFilter} disabled={!filterColumn} className="w-full" size="sm">
                    Add Filter
                  </Button>
                </div>
              </div>

              {/* Operations */}
              <div className="border-t pt-4">
                <h4 className="font-medium mb-2">Applied Operations ({operations.length})</h4>
                <ScrollArea className="h-32">
                  {operations.length === 0 ? (
                    <p className="text-sm text-muted-foreground">No operations applied</p>
                  ) : (
                    <div className="space-y-1">
                      {operations.map((op, i) => (
                        <Badge key={i} variant="secondary" className="mr-1">
                          {op.type}: {JSON.stringify(op.config).substring(0, 30)}...
                        </Badge>
                      ))}
                    </div>
                  )}
                </ScrollArea>
              </div>

              {/* Actions */}
              <div className="flex gap-2 flex-wrap">
                <Button variant="outline" size="sm" onClick={onUndo} disabled={!canUndo}>
                  <Undo2 className="h-4 w-4 mr-1" />
                  Undo
                </Button>
                <Button variant="outline" size="sm" onClick={onReset}>
                  <RotateCcw className="h-4 w-4 mr-1" />
                  Reset
                </Button>
                <Button variant="outline" size="sm" onClick={onShowCode}>
                  <Code className="h-4 w-4 mr-1" />
                  Code
                </Button>
              </div>
            </>
          )}

          {error && (
            <Alert variant="destructive">
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}
        </CardContent>
      </Card>

      {/* Preview */}
      <Card className="flex-1 flex flex-col">
        <CardHeader className="flex-shrink-0">
          <CardTitle>Data Preview</CardTitle>
          <CardDescription>
            {sessionId ? `${rowCount} rows, ${schema.length} columns` : "Start a session to preview data"}
          </CardDescription>
        </CardHeader>
        <CardContent className="flex-1 overflow-hidden">
          {showCode && code ? (
            <div className="h-full flex flex-col">
              <div className="flex justify-between items-center mb-2 flex-shrink-0">
                <h4 className="font-medium">Generated Python Code</h4>
                <Button variant="ghost" size="sm" onClick={() => setShowCode(false)}>
                  Show Data
                </Button>
              </div>
              <ScrollArea className="flex-1">
                <pre className="text-sm p-4 bg-muted rounded-md overflow-x-auto">
                  {code}
                </pre>
              </ScrollArea>
            </div>
          ) : sessionId && schema.length > 0 ? (
            <ScrollArea className="h-full">
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b">
                      {schema.map((col) => (
                        <th key={col.name} className="px-3 py-2 text-left font-medium whitespace-nowrap">
                          {col.name}
                          <Badge variant="outline" className="ml-2 text-xs">
                            {col.dtype}
                          </Badge>
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {schema[0] &&
                      data[schema[0].name]?.slice(0, 100).map((_, rowIdx) => (
                        <tr key={rowIdx} className="border-b">
                          {schema.map((col) => (
                            <td key={col.name} className="px-3 py-2 font-mono text-xs whitespace-nowrap">
                              {String(data[col.name]?.[rowIdx] ?? "")}
                            </td>
                          ))}
                        </tr>
                      ))}
                  </tbody>
                </table>
              </div>
            </ScrollArea>
          ) : (
            <div className="text-center py-12 text-muted-foreground">
              Select a table and start a session to preview and transform data.
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
