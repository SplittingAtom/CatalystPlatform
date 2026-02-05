"use client";

import { useState, useCallback, useEffect, useRef, useImperativeHandle, forwardRef } from "react";
import { useDroppable } from "@dnd-kit/core";
import {
  Play,
  AlertCircle,
  Copy,
  Check,
  Code2,
  Link2,
  AlertTriangle,
  Minimize2,
  Maximize2,
  History,
  Bookmark,
  Loader2,
} from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { ResultsPanel } from "../results-panel";
import { addToQueryHistory } from "../query-history";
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
  JoinSuggestion,
  TableSchema,
  FilterGroup,
  SortConfig,
  AggregationConfig,
} from "../types";
import { TableCard } from "./table-card";
import { JoinLines } from "./join-line";
import { CanvasToolbar } from "./canvas-toolbar";
import { FieldSelection } from "./field-selection";
import { FilterBuilder } from "./filter-builder";
import { SortBuilder } from "./sort-builder";
import { AggregationBuilder } from "./aggregation-builder";

type RightPanel = "history" | "saved" | null;

interface VisualBuilderProps {
  onSwitchToSql?: (sql: string) => void;
  rightPanel?: RightPanel;
  onToggleRightPanel?: (panel: RightPanel) => void;
}

export interface VisualBuilderRef {
  addTable: (domain: string, database: string, table: string) => Promise<void>;
  handleColumnDrop: (sourceTableId: string, sourceColumn: string, targetTableId: string, targetColumn: string) => void;
}

export const VisualBuilder = forwardRef<VisualBuilderRef, VisualBuilderProps>(
  function VisualBuilder({ onSwitchToSql, rightPanel, onToggleRightPanel }, ref) {
    // Visual query state
    const [state, setState] = useState<VisualQueryState>({
      tables: [],
      joins: [],
      selectedColumns: [],
      filters: {
        id: "root-filter",
        logic: "AND",
        conditions: [],
      },
      sorts: [],
      aggregation: {
        enabled: false,
        groupByColumns: [],
        aggregates: [],
      },
    });

    // UI state
    const [loading, setLoading] = useState(false);
    const [result, setResult] = useState<QueryResult | null>(null);
    const [error, setError] = useState<string | null>(null);
    const [queryTime, setQueryTime] = useState<number | null>(null);
    const [copied, setCopied] = useState(false);
    const [showCode, setShowCode] = useState(false);
    const [zoom, setZoom] = useState(100);
    const [canvasCollapsed, setCanvasCollapsed] = useState(false);
    const [elapsedTime, setElapsedTime] = useState<number>(0);
    const elapsedTimerRef = useRef<NodeJS.Timeout | null>(null);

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
    const canvasRef = useRef<HTMLDivElement>(null);
    // Ref to track current state for use in callbacks without stale closures
    const stateRef = useRef(state);

    useEffect(() => {
      isMounted.current = true;
      return () => {
        isMounted.current = false;
      };
    }, []);

    // Keep stateRef in sync with state
    useEffect(() => {
      stateRef.current = state;
    }, [state]);

    // Elapsed timer during query execution
    useEffect(() => {
      if (loading) {
        setElapsedTime(0);
        elapsedTimerRef.current = setInterval(() => {
          setElapsedTime(prev => prev + 100);
        }, 100);
      } else {
        if (elapsedTimerRef.current) {
          clearInterval(elapsedTimerRef.current);
          elapsedTimerRef.current = null;
        }
      }
      return () => {
        if (elapsedTimerRef.current) clearInterval(elapsedTimerRef.current);
      };
    }, [loading]);

    // Generate SQL from current state
    const { sql: generatedSql, warnings } = generateSqlWithLimit(state, 1000);
    const validationErrors = validateVisualQuery(state);


    // Canvas droppable
    const { setNodeRef: setCanvasDropRef, isOver } = useDroppable({
      id: "visual-canvas",
    });

    // Combine refs for canvas
    const setCanvasRefCombined = useCallback((node: HTMLDivElement | null) => {
      setCanvasDropRef(node);
      (canvasRef as React.MutableRefObject<HTMLDivElement | null>).current = node;
    }, [setCanvasDropRef]);

    // Zoom handlers
    const handleZoomIn = useCallback(() => {
      setZoom((prev) => Math.min(prev + 25, 200));
    }, []);

    const handleZoomOut = useCallback(() => {
      setZoom((prev) => Math.max(prev - 25, 50));
    }, []);

    const handleFitAll = useCallback(() => {
      if (state.tables.length === 0 || !canvasRef.current) return;

      // Calculate bounding box of all tables
      const padding = 50;
      const tableWidth = 240; // Approximate table card width
      const tableHeight = 200; // Approximate table card height

      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      for (const table of state.tables) {
        minX = Math.min(minX, table.position.x);
        minY = Math.min(minY, table.position.y);
        maxX = Math.max(maxX, table.position.x + tableWidth);
        maxY = Math.max(maxY, table.position.y + tableHeight);
      }

      const contentWidth = maxX - minX + padding * 2;
      const contentHeight = maxY - minY + padding * 2;

      const canvasWidth = canvasRef.current.clientWidth;
      const canvasHeight = canvasRef.current.clientHeight;

      const scaleX = canvasWidth / contentWidth;
      const scaleY = canvasHeight / contentHeight;
      const scale = Math.min(scaleX, scaleY, 2); // Max 200%

      setZoom(Math.round(scale * 100));
    }, [state.tables]);

    const handleResetCanvas = useCallback(() => {
      if (state.tables.length === 0) return;
      if (window.confirm("Clear all tables from canvas?")) {
        setState({
          tables: [],
          joins: [],
          selectedColumns: [],
          filters: { id: "root-filter", logic: "AND", conditions: [] },
          sorts: [],
          aggregation: { enabled: false, groupByColumns: [], aggregates: [] },
        });
        setResult(null);
        setError(null);
      }
    }, [state.tables.length]);

    const handleAutoLayout = useCallback(() => {
      if (state.tables.length === 0) return;

      setState((prev) => {
        const columns = 3;
        const spacingX = 400;
        const spacingY = 300;
        const startX = 50;
        const startY = 50;

        const newTables = prev.tables.map((table, index) => ({
          ...table,
          position: {
            x: startX + (index % columns) * spacingX,
            y: startY + Math.floor(index / columns) * spacingY,
          },
        }));

        return { ...prev, tables: newTables };
      });
    }, [state.tables.length]);

    // Handle adding a table to the canvas
    const addTableToCanvas = useCallback(
      async (catalog: string, namespace: string, table: string) => {
        const fullName = `${catalog}.${namespace}.${table}`;

        // Check if table already exists using the ref for current state
        if (stateRef.current.tables.some((t) => t.schema.fullName === fullName)) {
          return;
        }

        // Fetch table schema with proper error handling
        let result;
        try {
          result = await getFullTableInfo(catalog, namespace, table);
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
          catalog,
          namespace,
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
          const baseX = 50 + (existingCount % 3) * 400;
          const baseY = 50 + Math.floor(existingCount / 3) * 300;

          const newTable: CanvasTable = {
            id: `table-${Date.now()}-${Math.random().toString(36).substring(2, 11)}`,
            schema: tableSchema,
            position: { x: baseX, y: baseY },
          };

          const newTables = [...prev.tables, newTable];

          // Detect join suggestions for the new table
          const suggestions = detectAllJoinSuggestions(newTable, prev.tables);

          // If high-confidence suggestion found, auto-create the join
          let newJoins = prev.joins;
          if (suggestions.length > 0 && prev.tables.length > 0) {
            const highConfidence = suggestions.find((s) => s.confidence === "high");
            if (highConfidence) {
              // Auto-create the join
              const autoJoin: JoinConfig = {
                id: `join-${Date.now()}-${Math.random().toString(36).substring(2, 11)}`,
                leftTableId: highConfidence.leftTableId,
                rightTableId: highConfidence.rightTableId,
                leftColumn: highConfidence.leftColumn,
                rightColumn: highConfidence.rightColumn,
                joinType: "INNER",
              };
              newJoins = [...prev.joins, autoJoin];

              logWorkload("query", "join_auto_created", {
                leftTable: prev.tables.find((t) => t.id === highConfidence.leftTableId)?.schema.fullName || newTable.schema.fullName,
                rightTable: prev.tables.find((t) => t.id === highConfidence.rightTableId)?.schema.fullName || newTable.schema.fullName,
                leftColumn: highConfidence.leftColumn,
                rightColumn: highConfidence.rightColumn,
                confidence: highConfidence.confidence,
              });
            }
          }

          return { ...prev, tables: newTables, joins: newJoins };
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

    // Handle column removal from field selection panel
    const handleRemoveColumn = useCallback((tableId: string, column: string) => {
      handleColumnSelect(tableId, column, false);
    }, [handleColumnSelect]);

    // Clear all selected columns
    const handleClearAllColumns = useCallback(() => {
      setState((prev) => ({ ...prev, selectedColumns: [] }));
    }, []);

    // Handle filter changes
    const handleFiltersChange = useCallback((filters: FilterGroup) => {
      setState((prev) => ({ ...prev, filters }));
    }, []);

    // Handle sort changes
    const handleSortsChange = useCallback((sorts: SortConfig[]) => {
      setState((prev) => ({ ...prev, sorts }));
    }, []);

    // Handle aggregation changes
    const handleAggregationChange = useCallback((aggregation: AggregationConfig) => {
      setState((prev) => ({ ...prev, aggregation }));
    }, []);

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

    // Handle join type toggle (right-click cycles through: INNER -> LEFT -> RIGHT -> FULL -> INNER)
    const handleJoinTypeToggle = useCallback((joinId: string) => {
      const typeOrder: Array<"INNER" | "LEFT" | "RIGHT" | "FULL"> = ["INNER", "LEFT", "RIGHT", "FULL"];
      setState((prev) => ({
        ...prev,
        joins: prev.joins.map((j) => {
          if (j.id !== joinId) return j;
          const currentIndex = typeOrder.indexOf(j.joinType);
          const nextIndex = (currentIndex + 1) % typeOrder.length;
          return { ...j, joinType: typeOrder[nextIndex] };
        }),
      }));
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
        const durationMs = endTime - startTime;

        if (response.error) {
          setError(response.error);
          setResult(null);
          logWorkload("query", "visual_query_failed", {
            sql: generatedSql.substring(0, 100),
            error: response.error,
          });
          // Add to history even on error
          addToQueryHistory({
            sql: generatedSql,
            executedAt: new Date().toISOString(),
            rowCount: null,
            durationMs: durationMs,
            status: "error",
            errorMessage: response.error,
          });
        } else if (response.data) {
          setResult(response.data);
          setQueryTime(durationMs);
          logWorkload("query", "visual_query_executed", {
            sql: generatedSql.substring(0, 100),
            rows: response.data.row_count,
            duration_ms: durationMs,
            tables: state.tables.length,
            joins: state.joins.length,
          });
          // Add to history on success
          addToQueryHistory({
            sql: generatedSql,
            executedAt: new Date().toISOString(),
            rowCount: response.data.row_count,
            durationMs: durationMs,
            status: "success",
          });
        }
      } catch (err) {
        setError(`Unexpected error: ${String(err)}`);
        setResult(null);
      } finally {
        setLoading(false);
      }
    }

    // Copy SQL
    async function handleCopySql() {
      try {
        if (navigator.clipboard?.writeText) {
          await navigator.clipboard.writeText(generatedSql);
        } else {
          const textarea = document.createElement("textarea");
          textarea.value = generatedSql;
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
        console.error("Failed to copy:", err);
      }
    }

    return (
      <>
        <div className="flex flex-col gap-4 h-full overflow-hidden">
          {/* Canvas and Controls */}
          <Card className={`flex flex-col overflow-hidden ${canvasCollapsed ? "flex-none" : "flex-shrink-0"}`}>
            <CardHeader className="pb-2 flex-shrink-0">
              <div className="flex items-center justify-between">
                <CardTitle className="text-base flex items-center gap-2">
                  <Link2 className="h-5 w-5" />
                  Visual Query Builder
                  <Button
                    variant="ghost"
                    size="icon"
                    className="h-6 w-6 ml-1"
                    onClick={() => setCanvasCollapsed(!canvasCollapsed)}
                    title={canvasCollapsed ? "Expand" : "Minimize"}
                    aria-label={canvasCollapsed ? "Expand visual builder" : "Minimize visual builder"}
                  >
                    {canvasCollapsed ? (
                      <Maximize2 className="h-4 w-4" />
                    ) : (
                      <Minimize2 className="h-4 w-4" />
                    )}
                  </Button>
                </CardTitle>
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
            {!canvasCollapsed && (
              <CardContent className="overflow-hidden flex flex-col gap-3 flex-shrink-0">
                {/* Canvas Toolbar */}
                <CanvasToolbar
                  zoom={zoom}
                  onZoomIn={handleZoomIn}
                  onZoomOut={handleZoomOut}
                  onFitAll={handleFitAll}
                  onResetCanvas={handleResetCanvas}
                  onAutoLayout={handleAutoLayout}
                  tableCount={state.tables.length}
                  joinCount={state.joins.length}
                />

                {/* Warnings */}
                {warnings.length > 0 && (
                  <Alert variant="default" className="bg-yellow-500/10 border-yellow-500/50">
                    <AlertTriangle className="h-4 w-4 text-yellow-500" />
                    <AlertDescription className="text-yellow-700 dark:text-yellow-300">
                      {warnings.join("; ")}
                    </AlertDescription>
                  </Alert>
                )}

                {/* Validation errors */}
                {validationErrors.length > 0 && (
                  <Alert variant="destructive">
                    <AlertCircle className="h-4 w-4" />
                    <AlertDescription>
                      Validation errors: {validationErrors.join("; ")}
                    </AlertDescription>
                  </Alert>
                )}

                {/* Generated SQL (collapsible) */}
                {showCode && (
                  <div className="bg-muted rounded-md p-3 font-mono text-xs overflow-auto max-h-40">
                    <pre className="whitespace-pre-wrap">{generatedSql}</pre>
                  </div>
                )}

                {/* Canvas */}
                <div
                  ref={setCanvasRefCombined}
                  className={`relative min-h-[150px] h-[25vh] rounded-lg border-2 border-dashed transition-colors overflow-auto ${
                    isOver ? "border-primary bg-primary/5" : "border-muted-foreground/25"
                  }`}
                  style={{
                    transform: `scale(${zoom / 100})`,
                    transformOrigin: "top left",
                  }}
                >
                  {state.tables.length === 0 ? (
                    <div className="absolute inset-0 flex items-center justify-center">
                      <div className="text-center text-muted-foreground">
                        <p className="text-lg font-medium">Drag tables here</p>
                        <p className="text-sm mt-1">
                          Drag tables from the left panel or double-click to add
                        </p>
                      </div>
                    </div>
                  ) : (
                    <div className="relative min-w-full p-4">
                      {/* Join lines (rendered behind cards) */}
                      <JoinLines
                        joins={state.joins}
                        tables={state.tables}
                        selectedJoinId={selectedJoinId}
                        onJoinClick={handleJoinClick}
                        onJoinTypeToggle={handleJoinTypeToggle}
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

                {/* Field Selection Summary */}
                <FieldSelection
                  tables={state.tables}
                  selectedColumns={state.selectedColumns}
                  onRemoveColumn={handleRemoveColumn}
                  onClearAll={handleClearAllColumns}
                />

                {/* Query Modifiers (Filter, Sort, Aggregation) - Horizontal layout */}
                {state.tables.length > 0 && (
                  <div className="grid grid-cols-3 gap-3">
                    <FilterBuilder
                      tables={state.tables}
                      filters={state.filters!}
                      onChange={handleFiltersChange}
                    />
                    <SortBuilder
                      tables={state.tables}
                      sorts={state.sorts || []}
                      onChange={handleSortsChange}
                    />
                    <AggregationBuilder
                      tables={state.tables}
                      aggregation={state.aggregation || { enabled: false, groupByColumns: [], aggregates: [] }}
                      onChange={handleAggregationChange}
                    />
                  </div>
                )}
              </CardContent>
            )}
          </Card>

          {/* Error Alert */}
          {error && (
            <Alert variant="destructive">
              <AlertCircle className="h-4 w-4" />
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}

          {/* Results */}
          <ResultsPanel
            result={result}
            loading={loading}
            queryTime={queryTime}
            emptyMessage={
              state.tables.length === 0
                ? "Drag tables to the canvas and click Execute to see results"
                : "Click Execute to run the query and see results"
            }
          />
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
