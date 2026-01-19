"use client";

import { useState, useCallback, useEffect, useRef, useImperativeHandle, forwardRef } from "react";
import { useDroppable } from "@dnd-kit/core";
import {
  Play,
  Download,
  AlertCircle,
  Copy,
  Check,
  Code2,
  Link2,
  AlertTriangle,
} from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  getFullTableInfo,
  executeSql,
  QueryResult,
  logWorkload,
} from "@/lib/api";
import { JoinDialog } from "./join-dialog";
import { generateSqlWithLimit, validateVisualQuery } from "./sql-generator";
import { detectAllJoinSuggestions } from "./join-detection";
import {
  VisualQueryState,
  CanvasTable,
  JoinConfig,
  SelectedColumn,
  JoinSuggestion,
  TableSchema,
} from "../types";
import { TableCard } from "./table-card";
import { JoinLines } from "./join-line";

interface VisualBuilderProps {
  onSwitchToSql?: (sql: string) => void;
}

export interface VisualBuilderRef {
  addTable: (domain: string, database: string, table: string) => Promise<void>;
  handleColumnDrop: (sourceTableId: string, sourceColumn: string, targetTableId: string, targetColumn: string) => void;
}

export const VisualBuilder = forwardRef<VisualBuilderRef, VisualBuilderProps>(
  function VisualBuilder({ onSwitchToSql }, ref) {
    // Visual query state
    const [state, setState] = useState<VisualQueryState>({
      tables: [],
      joins: [],
      selectedColumns: [],
    });

    // UI state
    const [loading, setLoading] = useState(false);
    const [result, setResult] = useState<QueryResult | null>(null);
    const [error, setError] = useState<string | null>(null);
    const [queryTime, setQueryTime] = useState<number | null>(null);
    const [copied, setCopied] = useState(false);
    const [showCode, setShowCode] = useState(false);

    // Join dialog state
    const [joinDialogOpen, setJoinDialogOpen] = useState(false);
    const [joinDialogTables, setJoinDialogTables] = useState<{
      left: CanvasTable | null;
      right: CanvasTable | null;
      existingJoin?: JoinConfig;
      suggestions: JoinSuggestion[];
    }>({ left: null, right: null, suggestions: [] });

    // Selected join for editing
    const [selectedJoinId, setSelectedJoinId] = useState<string | undefined>();

    // Track if component is mounted (for cleanup)
    const isMounted = useRef(true);
    useEffect(() => {
      isMounted.current = true;
      return () => {
        isMounted.current = false;
      };
    }, []);

    // Generate SQL from current state
    const { sql: generatedSql, warnings } = generateSqlWithLimit(state, 1000);
    const validationErrors = validateVisualQuery(state);

    // Canvas droppable
    const { setNodeRef: setCanvasRef, isOver } = useDroppable({
      id: "visual-canvas",
    });

    // Handle adding a table to the canvas
    const addTableToCanvas = useCallback(
      async (domain: string, database: string, table: string) => {
        const fullName = `${domain}.${database}.${table}`;

        // Use functional check to avoid stale closure
        let tableAlreadyExists = false;
        setState((prev) => {
          tableAlreadyExists = prev.tables.some((t) => t.schema.fullName === fullName);
          return prev;
        });
        if (tableAlreadyExists) {
          return;
        }

        // Fetch table schema with proper error handling
        let result;
        try {
          result = await getFullTableInfo(domain, database, table);
        } catch (err) {
          if (!isMounted.current) return;
          setError(`Network error loading schema for ${fullName}: ${String(err)}`);
          return;
        }

        if (!isMounted.current) return;

        if (result.error) {
          setError(`Failed to load schema for ${fullName}: ${result.error}`);
          return;
        }
        if (!result.data) {
          setError(`Failed to load schema for ${fullName}: No data returned`);
          return;
        }

        const tableSchema: TableSchema = {
          domain,
          database,
          table,
          fullName,
          sqlName: fullName.replace(/\./g, "_"),
          columns: result.data.schema.map((col) => ({
            field_id: col.field_id,
            name: col.name,
            type: col.type,
            nullable: col.nullable,
          })),
        };

        setState((prev) => {
          // Double-check the table wasn't added while fetching
          if (prev.tables.some((t) => t.schema.fullName === fullName)) {
            return prev;
          }

          // Calculate position based on existing tables
          const existingCount = prev.tables.length;
          const baseX = 50 + (existingCount % 3) * 280;
          const baseY = 50 + Math.floor(existingCount / 3) * 250;

          const newTable: CanvasTable = {
            id: `table-${Date.now()}-${Math.random().toString(36).substring(2, 11)}`,
            schema: tableSchema,
            position: { x: baseX, y: baseY },
          };

          const newTables = [...prev.tables, newTable];

          // Detect join suggestions for the new table
          const suggestions = detectAllJoinSuggestions(newTable, prev.tables);

          // If high-confidence suggestion found, open dialog
          if (suggestions.length > 0 && prev.tables.length > 0) {
            const highConfidence = suggestions.find((s) => s.confidence === "high");
            if (highConfidence) {
              const leftTable = prev.tables.find((t) => t.id === highConfidence.leftTableId) || newTable;
              const rightTable = prev.tables.find((t) => t.id === highConfidence.rightTableId) || newTable;

              // Delay to allow state update (only if still mounted)
              setTimeout(() => {
                if (!isMounted.current) return;
                setJoinDialogTables({
                  left: leftTable.id === newTable.id ? newTable : leftTable,
                  right: rightTable.id === newTable.id ? newTable : rightTable,
                  suggestions: suggestions.filter(
                    (s) =>
                      (s.leftTableId === leftTable.id && s.rightTableId === rightTable.id) ||
                      (s.leftTableId === rightTable.id && s.rightTableId === leftTable.id)
                  ),
                });
                setJoinDialogOpen(true);
              }, 100);
            }
          }

          return { ...prev, tables: newTables };
        });

        logWorkload("query", "table_added_to_canvas", { table: fullName });
      },
      []
    );

    // Handle column-to-column drop to create a join
    const handleColumnDrop = useCallback(
      (sourceTableId: string, sourceColumn: string, targetTableId: string, targetColumn: string) => {
        // Don't create join if same table
        if (sourceTableId === targetTableId) return;

        setState((prev) => {
          const leftTable = prev.tables.find((t) => t.id === sourceTableId);
          const rightTable = prev.tables.find((t) => t.id === targetTableId);

          if (!leftTable || !rightTable) return prev;

          // Check if join already exists between these tables
          const existingJoin = prev.joins.find(
            (j) =>
              (j.leftTableId === sourceTableId && j.rightTableId === targetTableId) ||
              (j.leftTableId === targetTableId && j.rightTableId === sourceTableId)
          );

          if (existingJoin) {
            // Update existing join with new columns
            return {
              ...prev,
              joins: prev.joins.map((j) =>
                j.id === existingJoin.id
                  ? { ...j, leftColumn: sourceColumn, rightColumn: targetColumn }
                  : j
              ),
            };
          }

          // Create new join
          const newJoin = {
            id: `join-${Date.now()}-${Math.random().toString(36).substring(2, 11)}`,
            leftTableId: sourceTableId,
            rightTableId: targetTableId,
            leftColumn: sourceColumn,
            rightColumn: targetColumn,
            joinType: "INNER" as const,
          };

          logWorkload("query", "join_created_by_drag", {
            leftTable: leftTable.schema.fullName,
            rightTable: rightTable.schema.fullName,
            leftColumn: sourceColumn,
            rightColumn: targetColumn,
          });

          return { ...prev, joins: [...prev.joins, newJoin] };
        });
      },
      []
    );

    // Handle create join button click
    const handleCreateJoinFromButton = useCallback(
      (tableId: string) => {
        setState((prev) => {
          const clickedTable = prev.tables.find((t) => t.id === tableId);
          const otherTable = prev.tables.find((t) => t.id !== tableId);

          if (!clickedTable || !otherTable) return prev;

          // Open join dialog
          const suggestions = detectAllJoinSuggestions(clickedTable, [otherTable]);

          setTimeout(() => {
            if (!isMounted.current) return;
            setJoinDialogTables({
              left: clickedTable,
              right: otherTable,
              suggestions,
            });
            setJoinDialogOpen(true);
          }, 0);

          return prev;
        });
      },
      []
    );

    // Expose methods via ref
    useImperativeHandle(ref, () => ({
      addTable: addTableToCanvas,
      handleColumnDrop,
    }), [addTableToCanvas, handleColumnDrop]);

    // Handle removing a table
    const removeTable = useCallback((tableId: string) => {
      setState((prev) => ({
        tables: prev.tables.filter((t) => t.id !== tableId),
        joins: prev.joins.filter(
          (j) => j.leftTableId !== tableId && j.rightTableId !== tableId
        ),
        selectedColumns: prev.selectedColumns.filter((c) => c.tableId !== tableId),
      }));
    }, []);

    // Handle column selection
    const handleColumnSelect = useCallback(
      (tableId: string, column: string, selected: boolean) => {
        setState((prev) => {
          if (selected) {
            return {
              ...prev,
              selectedColumns: [...prev.selectedColumns, { tableId, column }],
            };
          } else {
            return {
              ...prev,
              selectedColumns: prev.selectedColumns.filter(
                (c) => !(c.tableId === tableId && c.column === column)
              ),
            };
          }
        });
      },
      []
    );

    // Handle join creation
    const handleCreateJoin = useCallback(
      (join: Omit<JoinConfig, "id">) => {
        const newJoin: JoinConfig = {
          ...join,
          id: `join-${Date.now()}-${Math.random().toString(36).substring(2, 11)}`,
        };

        setState((prev) => ({
          ...prev,
          joins: [...prev.joins, newJoin],
        }));

        logWorkload("query", "join_created", {
          leftTable: join.leftTableId,
          rightTable: join.rightTableId,
          joinType: join.joinType,
        });
      },
      []
    );

    // Handle join deletion
    const handleDeleteJoin = useCallback((joinId: string) => {
      setState((prev) => ({
        ...prev,
        joins: prev.joins.filter((j) => j.id !== joinId),
      }));
      setSelectedJoinId(undefined);
    }, []);

    // Handle join click
    const handleJoinClick = useCallback(
      (joinId: string) => {
        const join = state.joins.find((j) => j.id === joinId);
        if (!join) return;

        const leftTable = state.tables.find((t) => t.id === join.leftTableId);
        const rightTable = state.tables.find((t) => t.id === join.rightTableId);

        if (leftTable && rightTable) {
          setJoinDialogTables({
            left: leftTable,
            right: rightTable,
            existingJoin: join,
            suggestions: [],
          });
          setJoinDialogOpen(true);
          setSelectedJoinId(joinId);
        }
      },
      [state.joins, state.tables]
    );

    // Handle join update
    const handleUpdateJoin = useCallback(
      (join: Omit<JoinConfig, "id">) => {
        if (!joinDialogTables.existingJoin) {
          handleCreateJoin(join);
          return;
        }

        setState((prev) => ({
          ...prev,
          joins: prev.joins.map((j) =>
            j.id === joinDialogTables.existingJoin!.id
              ? { ...join, id: j.id }
              : j
          ),
        }));
      },
      [joinDialogTables.existingJoin, handleCreateJoin]
    );

    // Execute query
    async function handleExecute() {
      if (validationErrors.length > 0) {
        setError(validationErrors.join("; "));
        setResult(null);
        return;
      }

      if (!generatedSql || generatedSql.startsWith("--")) {
        setError("No valid query to execute");
        setResult(null);
        return;
      }

      setLoading(true);
      setError(null);
      setQueryTime(null);

      try {
        const startTime = Date.now();
        const response = await executeSql(generatedSql);
        const endTime = Date.now();

        if (response.error) {
          setError(response.error);
          setResult(null);
          logWorkload("query", "visual_query_failed", {
            sql: generatedSql.substring(0, 100),
            error: response.error,
          });
        } else if (response.data) {
          setResult(response.data);
          setQueryTime(endTime - startTime);
          logWorkload("query", "visual_query_executed", {
            sql: generatedSql.substring(0, 100),
            rows: response.data.row_count,
            duration_ms: endTime - startTime,
            tables: state.tables.length,
            joins: state.joins.length,
          });
        }
      } catch (err) {
        setError(`Unexpected error: ${String(err)}`);
        setResult(null);
      } finally {
        setLoading(false);
      }
    }

    // Export CSV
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
      a.download = "visual_query_result.csv";
      a.click();
      URL.revokeObjectURL(url);
    }

    // Copy SQL
    async function handleCopySql() {
      await navigator.clipboard.writeText(generatedSql);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    }

    return (
      <>
        <div className="flex flex-col gap-4 h-full overflow-hidden">
          {/* Canvas and Controls */}
          <Card className="flex-[2] flex flex-col overflow-hidden min-h-0">
            <CardHeader className="pb-2 flex-shrink-0">
              <div className="flex items-center justify-between">
                <CardTitle className="text-base flex items-center gap-2">
                  <Link2 className="h-5 w-5" />
                  Visual Query Builder
                  {state.tables.length > 0 && (
                    <Badge variant="secondary" className="ml-2">
                      {state.tables.length} table{state.tables.length !== 1 ? "s" : ""}
                    </Badge>
                  )}
                  {state.joins.length > 0 && (
                    <Badge variant="outline" className="ml-1">
                      {state.joins.length} join{state.joins.length !== 1 ? "s" : ""}
                    </Badge>
                  )}
                </CardTitle>
                <div className="flex gap-2">
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setShowCode(!showCode)}
                  >
                    <Code2 className="h-4 w-4 mr-1" />
                    {showCode ? "Hide SQL" : "View SQL"}
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={handleCopySql}
                    disabled={state.tables.length === 0}
                  >
                    {copied ? (
                      <Check className="h-4 w-4 mr-1" />
                    ) : (
                      <Copy className="h-4 w-4 mr-1" />
                    )}
                    {copied ? "Copied" : "Copy SQL"}
                  </Button>
                  <Button
                    onClick={handleExecute}
                    disabled={state.tables.length === 0 || loading || validationErrors.length > 0}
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
            <CardContent className="flex-1 overflow-hidden flex flex-col gap-4">
              {/* Warnings */}
              {warnings.length > 0 && (
                <Alert variant="default" className="bg-yellow-500/10 border-yellow-500/50">
                  <AlertTriangle className="h-4 w-4 text-yellow-500" />
                  <AlertDescription className="text-yellow-700 dark:text-yellow-300">
                    {warnings.join("; ")}
                  </AlertDescription>
                </Alert>
              )}

              {/* Generated SQL (collapsible) */}
              {showCode && (
                <div className="bg-muted rounded-md p-3 font-mono text-xs overflow-auto max-h-32">
                  <pre>{generatedSql}</pre>
                </div>
              )}

              {/* Canvas */}
              <div
                ref={setCanvasRef}
                className={`relative flex-1 min-h-0 rounded-lg border-2 border-dashed transition-colors overflow-auto ${
                  isOver ? "border-primary bg-primary/5" : "border-muted-foreground/25"
                }`}
              >
                {state.tables.length === 0 ? (
                  <div className="absolute inset-0 flex items-center justify-center">
                    <div className="text-center text-muted-foreground">
                      <p className="text-lg font-medium">Drag tables here</p>
                      <p className="text-sm mt-1">
                        Drag tables from the left panel to start building your query
                      </p>
                    </div>
                  </div>
                ) : (
                  <div className="relative min-w-full min-h-full p-4">
                    {/* Join lines (rendered behind cards) */}
                    <JoinLines
                      joins={state.joins}
                      tables={state.tables}
                      selectedJoinId={selectedJoinId}
                      onJoinClick={handleJoinClick}
                    />

                    {/* Table cards */}
                    {state.tables.map((table) => (
                      <TableCard
                        key={table.id}
                        table={table}
                        selectedColumns={state.selectedColumns}
                        onRemove={removeTable}
                        onColumnSelect={handleColumnSelect}
                        onCreateJoin={handleCreateJoinFromButton}
                        showLinkButton={state.tables.length > 1}
                      />
                    ))}
                  </div>
                )}
              </div>
            </CardContent>
          </Card>

          {/* Results */}
          <Card className="flex-1 flex flex-col overflow-hidden min-h-0 max-h-[300px]">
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
                <div className="h-full overflow-auto">
                  <table className="text-sm">
                    <thead>
                      <tr className="border-b">
                        {result.schema.map((col) => (
                          <th
                            key={col.name}
                            className="px-3 py-2 text-left font-medium whitespace-nowrap sticky top-0 bg-card"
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
              ) : (
                <div className="text-center py-8 text-muted-foreground">
                  {state.tables.length === 0
                    ? "Drag tables to the canvas and click Execute to see results"
                    : "Click Execute to run the query and see results"}
                </div>
              )}
            </CardContent>
          </Card>
        </div>

        {/* Join Dialog */}
        <JoinDialog
          open={joinDialogOpen}
          onOpenChange={(open) => {
            setJoinDialogOpen(open);
            if (!open) {
              setSelectedJoinId(undefined);
              setJoinDialogTables({ left: null, right: null, suggestions: [] });
            }
          }}
          leftTable={joinDialogTables.left}
          rightTable={joinDialogTables.right}
          existingJoin={joinDialogTables.existingJoin}
          suggestions={joinDialogTables.suggestions}
          onSave={handleUpdateJoin}
          onDelete={handleDeleteJoin}
        />
      </>
    );
  }
);
