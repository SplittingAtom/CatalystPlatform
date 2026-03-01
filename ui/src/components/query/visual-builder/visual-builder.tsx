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
import { recordQueryExecution, extractTableRefs } from "@/lib/query-history-api";
import {
  getFullTableInfo,
  executeSql,
  QueryResult,
  logWorkload,
} from "@/lib/api";
import { toast } from "sonner";
import { JoinDialog } from "./join-dialog";
import { generateSqlWithLimit, validateVisualQuery } from "./sql-generator";
import { parseSqlToVisual } from "./sql-to-visual";
import { detectAllJoinSuggestions } from "./join-detection";
import {
  VisualQueryState,
  CanvasTable,
  JoinConfig,
  JoinSuggestion,
  TableSchema,
  FilterGroup,
  FilterCondition,
  SelectedColumn,
  SortConfig,
  AggregationConfig,
  AggregateColumn,
  LimitConfig,
} from "../types";
import { TableCard } from "./table-card";
import { JoinLines } from "./join-line";
import { CanvasToolbar } from "./canvas-toolbar";
import { FieldSelection } from "./field-selection";
import { FilterBuilder } from "./filter-builder";
import { SortBuilder } from "./sort-builder";
import { AggregationBuilder } from "./aggregation-builder";
import { LimitBuilder } from "./limit-builder";
import { TABLE_CARD } from "@/lib/constants";

type RightPanel = "history" | "saved" | null;

interface VisualBuilderProps {
  onSwitchToSql?: (sql: string) => void;
  rightPanel?: RightPanel;
  onToggleRightPanel?: (panel: RightPanel) => void;
  initialState?: VisualQueryState;
}

export interface VisualBuilderRef {
  addTable: (domain: string, database: string, table: string) => Promise<void>;
  handleColumnDrop: (sourceTableId: string, sourceColumn: string, targetTableId: string, targetColumn: string) => void;
  /** Returns the current generated SQL from the visual query state */
  getGeneratedSql: () => string;
  /** Parse SQL and populate the visual builder canvas */
  loadFromSql: (sql: string) => Promise<void>;
  /** Returns the current visual query state */
  getState: () => VisualQueryState;
}

export const VisualBuilder = forwardRef<VisualBuilderRef, VisualBuilderProps>(
  function VisualBuilder({ onSwitchToSql, rightPanel, onToggleRightPanel, initialState }, ref) {
    // Visual query state
    const [state, setState] = useState<VisualQueryState>(
      initialState ?? {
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
        limit: {
          enabled: true,
          value: 1000,
        },
      }
    );

    // UI state
    const [parsingFromSql, setParsingFromSql] = useState(false);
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

    // Panel resize state
    const [panelHeight, setPanelHeight] = useState(450);
    const resizeDrag = useRef<{ startY: number; startH: number } | null>(null);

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

    // Resize handle: listen for mousemove/mouseup globally
    useEffect(() => {
      function onMouseMove(e: MouseEvent) {
        if (!resizeDrag.current) return;
        const delta = e.clientY - resizeDrag.current.startY;
        setPanelHeight(Math.max(200, Math.min(800, resizeDrag.current.startH + delta)));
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
      resizeDrag.current = { startY: e.clientY, startH: panelHeight };
      document.body.style.cursor = 'row-resize';
      document.body.style.userSelect = 'none';
      e.preventDefault();
    }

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
    const limitValue = state.limit?.enabled ? (state.limit.value || undefined) : undefined;
    const { sql: generatedSql, warnings } = generateSqlWithLimit(state, limitValue);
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

      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      for (const table of state.tables) {
        const cardHeight = TABLE_CARD.HEADER_HEIGHT + TABLE_CARD.SELECT_ALL_HEIGHT
          + (table.height ?? TABLE_CARD.DEFAULT_SCROLL_HEIGHT) + TABLE_CARD.FOOTER_HEIGHT;
        minX = Math.min(minX, table.position.x);
        minY = Math.min(minY, table.position.y);
        maxX = Math.max(maxX, table.position.x + TABLE_CARD.WIDTH);
        maxY = Math.max(maxY, table.position.y + cardHeight);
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

    // Handle table position change (from header drag)
    const handleTablePositionChange = useCallback(
      (tableId: string, position: { x: number; y: number }) => {
        setState((prev) => ({
          ...prev,
          tables: prev.tables.map((t) =>
            t.id === tableId ? { ...t, position } : t
          ),
        }));
      },
      []
    );

    // Handle table height change (from resize handle)
    const handleTableHeightChange = useCallback(
      (tableId: string, height: number) => {
        setState((prev) => ({
          ...prev,
          tables: prev.tables.map((t) =>
            t.id === tableId ? { ...t, height } : t
          ),
        }));
      },
      []
    );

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

    // Load visual state from a SQL string
    const loadFromSql = useCallback(
      async (sql: string) => {
        if (!sql.trim()) return;

        setParsingFromSql(true);
        try {
          // Parse SQL to intermediate representation
          let parsed;
          try {
            parsed = parseSqlToVisual(sql);
          } catch (err) {
            toast.error(
              err instanceof Error ? err.message : "Failed to parse SQL"
            );
            return;
          }

          if (parsed.tables.length === 0) {
            toast.warning("No tables found in SQL");
            return;
          }

          // Fetch all table schemas in parallel
          const schemaResults = await Promise.allSettled(
            parsed.tables.map((t) =>
              getFullTableInfo(t.catalog, t.namespace, t.table)
            )
          );

          if (!isMounted.current) return;

          // Build canvas tables from successful fetches
          const canvasTables: CanvasTable[] = [];
          const failedTables: string[] = [];
          const fullNameToId = new Map<string, string>();

          for (let i = 0; i < parsed.tables.length; i++) {
            const t = parsed.tables[i];
            const fullName = `${t.catalog}.${t.namespace}.${t.table}`;
            const result = schemaResults[i];

            if (result.status === "rejected" || (result.status === "fulfilled" && (result.value.error || !result.value.data))) {
              failedTables.push(fullName);
              continue;
            }

            const data = result.value.data!;
            const tableSchema: TableSchema = {
              catalog: t.catalog,
              namespace: t.namespace,
              table: t.table,
              fullName,
              sqlName: fullName.replace(/\./g, "_"),
              columns: data.schema.map((col) => ({
                field_id: col.field_id,
                name: col.name,
                type: col.type,
                nullable: col.nullable,
              })),
            };

            const tableId = `table-${Date.now()}-${i}-${Math.random().toString(36).substring(2, 9)}`;
            const col = i % 3;
            const row = Math.floor(i / 3);

            canvasTables.push({
              id: tableId,
              schema: tableSchema,
              position: { x: 50 + col * 400, y: 50 + row * 300 },
            });

            fullNameToId.set(fullName, tableId);
            // Also register by alias if present
            if (t.alias) {
              fullNameToId.set(t.alias, tableId);
            }
          }

          if (failedTables.length > 0) {
            toast.warning(
              `Could not load schema for: ${failedTables.join(", ")}`
            );
          }

          if (canvasTables.length === 0) {
            toast.error("All table schemas failed to load");
            return;
          }

          // Helper to resolve a fullName to a table ID
          const resolveTableId = (fullName: string): string | undefined => {
            return fullNameToId.get(fullName);
          };

          // Map joins
          const joinConfigs: JoinConfig[] = [];
          for (const pj of parsed.joins) {
            const leftId = resolveTableId(pj.leftTable);
            const rightId = resolveTableId(pj.rightTable);
            if (!leftId || !rightId) continue;

            joinConfigs.push({
              id: `join-${Date.now()}-${Math.random().toString(36).substring(2, 9)}`,
              leftTableId: leftId,
              rightTableId: rightId,
              leftColumn: pj.leftColumn,
              rightColumn: pj.rightColumn,
              joinType: pj.joinType,
            });
          }

          // Map selected columns
          const selectedCols: SelectedColumn[] = [];
          for (const pc of parsed.selectedColumns) {
            const tableId = resolveTableId(pc.tableFullName);
            if (!tableId) continue;
            selectedCols.push({
              tableId,
              column: pc.column,
              alias: pc.alias,
            });
          }

          // Map filters
          const filterConditions: FilterCondition[] = [];
          for (const pf of parsed.filters) {
            const tableId = resolveTableId(pf.tableFullName);
            if (!tableId) continue;
            filterConditions.push({
              id: `filter-${Date.now()}-${Math.random().toString(36).substring(2, 9)}`,
              tableId,
              column: pf.column,
              operator: pf.operator,
              value: pf.value,
              value2: pf.value2,
            });
          }

          // Map sorts
          const sortConfigs: SortConfig[] = [];
          for (const ps of parsed.sorts) {
            const tableId = resolveTableId(ps.tableFullName);
            if (!tableId) continue;
            sortConfigs.push({
              id: `sort-${Date.now()}-${Math.random().toString(36).substring(2, 9)}`,
              tableId,
              column: ps.column,
              direction: ps.direction,
            });
          }

          // Map aggregation
          const hasAggregation = parsed.aggregates.length > 0 || parsed.groupByColumns.length > 0;
          const aggColumns: AggregateColumn[] = [];
          for (const pa of parsed.aggregates) {
            const tableId = resolveTableId(pa.tableFullName);
            if (!tableId) continue;
            // For COUNT(*), use first column of the table
            let column = pa.column;
            if (column === "*") {
              const table = canvasTables.find((t) => t.id === tableId);
              column = table?.schema.columns[0]?.name ?? column;
            }
            aggColumns.push({
              id: `agg-${Date.now()}-${Math.random().toString(36).substring(2, 9)}`,
              tableId,
              column,
              function: pa.function,
              alias: pa.alias,
            });
          }

          const groupByCols: SelectedColumn[] = [];
          for (const gb of parsed.groupByColumns) {
            const tableId = resolveTableId(gb.tableFullName);
            if (!tableId) continue;
            groupByCols.push({ tableId, column: gb.column });
          }

          // Build new state
          const newState: VisualQueryState = {
            tables: canvasTables,
            joins: joinConfigs,
            selectedColumns: selectedCols,
            filters: {
              id: "root-filter",
              logic: parsed.filterLogic,
              conditions: filterConditions,
            },
            sorts: sortConfigs,
            aggregation: {
              enabled: hasAggregation,
              groupByColumns: groupByCols,
              aggregates: aggColumns,
            },
          };

          setState(newState);
          setResult(null);
          setError(null);

          // Show parser warnings
          if (parsed.warnings.length > 0) {
            toast.warning(parsed.warnings.join("; "));
          }

          logWorkload("query", "sql_to_visual_loaded", {
            tables: canvasTables.length,
            joins: joinConfigs.length,
            filters: filterConditions.length,
          });
        } finally {
          if (isMounted.current) {
            setParsingFromSql(false);
          }
        }
      },
      []
    );

    // Expose methods via ref
    useImperativeHandle(ref, () => ({
      addTable: addTableToCanvas,
      handleColumnDrop,
      getGeneratedSql: () => generatedSql,
      loadFromSql,
      getState: () => state,
    }), [addTableToCanvas, handleColumnDrop, generatedSql, loadFromSql, state]);

    // Handle removing a table
    const removeTable = useCallback((tableId: string) => {
      setState((prev) => ({
        ...prev,
        tables: prev.tables.filter((t) => t.id !== tableId),
        joins: prev.joins.filter(
          (j) => j.leftTableId !== tableId && j.rightTableId !== tableId
        ),
        selectedColumns: prev.selectedColumns.filter((c) => c.tableId !== tableId),
        filters: prev.filters
          ? { ...prev.filters, conditions: prev.filters.conditions.filter((c) => c.tableId !== tableId) }
          : prev.filters,
        sorts: prev.sorts?.filter((s) => s.tableId !== tableId),
        aggregation: prev.aggregation
          ? {
              ...prev.aggregation,
              groupByColumns: prev.aggregation.groupByColumns.filter((c) => c.tableId !== tableId),
              aggregates: prev.aggregation.aggregates.filter((a) => a.tableId !== tableId),
            }
          : prev.aggregation,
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

    const handleLimitChange = useCallback((limit: LimitConfig) => {
      setState((prev) => ({ ...prev, limit }));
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
          // Add to history even on error (fire-and-forget)
          recordQueryExecution({
            sql: generatedSql,
            status: "error",
            durationMs: durationMs,
            errorMessage: response.error,
            backend: "duckdb",
            tablesReferenced: extractTableRefs(generatedSql),
            executedAt: new Date().toISOString(),
          }).catch(() => {});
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
          // Add to history on success (fire-and-forget)
          recordQueryExecution({
            sql: generatedSql,
            status: "success",
            rowCount: response.data.row_count,
            durationMs: durationMs,
            backend: "duckdb",
            tablesReferenced: extractTableRefs(generatedSql),
            executedAt: new Date().toISOString(),
          }).catch(() => {});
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
          <Card
            className={`flex flex-col overflow-hidden ${canvasCollapsed ? "flex-none" : "flex-shrink-0"}`}
            style={!canvasCollapsed ? { height: `${panelHeight}px` } : undefined}
          >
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
              <CardContent className="overflow-hidden flex flex-col gap-3 flex-1 min-h-0">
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
                {validationErrors.length > 0 && state.tables.length > 0 && (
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

                {/* Two-column layout: Canvas (2/3) | Config Panels (1/3) */}
                <div className="flex gap-3 flex-1 min-h-0">
                  {/* Left column - Canvas */}
                  <div className="flex flex-col gap-3 min-h-0" style={{ width: state.tables.length > 0 ? '66.67%' : '100%' }}>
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

                    {/* Canvas */}
                    <div
                      ref={setCanvasRefCombined}
                      className={`relative min-h-[150px] flex-1 rounded-lg border-2 border-dashed transition-colors overflow-auto ${
                        isOver ? "border-primary bg-primary/5" : "border-muted-foreground/25"
                      }`}
                    >
                      {/* Loading overlay for SQL-to-Visual parsing */}
                      {parsingFromSql && (
                        <div className="absolute inset-0 z-50 flex items-center justify-center bg-background/80">
                          <div className="flex flex-col items-center gap-2 text-muted-foreground">
                            <Loader2 className="h-6 w-6 animate-spin" />
                            <p className="text-sm font-medium">Loading from SQL...</p>
                          </div>
                        </div>
                      )}
                      {state.tables.length === 0 && !parsingFromSql ? (
                        <div className="absolute inset-0 flex items-center justify-center">
                          <div className="text-center text-muted-foreground">
                            <p className="text-lg font-medium">Drag tables here</p>
                            <p className="text-sm mt-1">
                              Drag tables from the left panel or double-click to add
                            </p>
                          </div>
                        </div>
                      ) : (
                        <div
                          className="relative min-w-full p-4"
                          style={{
                            transform: `scale(${zoom / 100})`,
                            transformOrigin: "top left",
                          }}
                        >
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
                              onPositionChange={handleTablePositionChange}
                              onHeightChange={handleTableHeightChange}
                              zoom={zoom}
                            />
                          ))}
                        </div>
                      )}
                    </div>

                  </div>

                  {/* Right column - Field Selection, Filter, Sort, Aggregation, Limit */}
                  {state.tables.length > 0 && (
                    <div className="flex flex-col gap-3 overflow-y-auto" style={{ width: '33.33%' }}>
                      <FieldSelection
                        tables={state.tables}
                        selectedColumns={state.selectedColumns}
                        onRemoveColumn={handleRemoveColumn}
                        onClearAll={handleClearAllColumns}
                      />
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
                      <LimitBuilder
                        limit={state.limit || { enabled: true, value: 1000 }}
                        onChange={handleLimitChange}
                      />
                    </div>
                  )}
                </div>
              </CardContent>
            )}
          </Card>

          {/* Resize Handle */}
          {!canvasCollapsed && (
            <div
              className="flex items-center justify-center py-1.5 cursor-row-resize shrink-0 group"
              onMouseDown={handleResizeStart}
            >
              <div className="w-10 h-1 rounded-full bg-border group-hover:bg-primary/50 transition-colors" />
            </div>
          )}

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
