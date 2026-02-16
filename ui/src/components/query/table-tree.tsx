"use client";

import { useState, useEffect, useMemo, useCallback, useRef } from "react";
import {
  ChevronRight,
  ChevronDown,
  Database,
  Hammer,
  Table2,
  Folder,
  GripVertical,
  Search,
  Type,
  Hash,
  Calendar,
  ToggleLeft,
  Clock,
  Binary,
  List,
  FileText,
  Wand2,
  Eye,
} from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import {
  ContextMenu,
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuSeparator,
  ContextMenuTrigger,
} from "@/components/ui/context-menu";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { getCatalogTree, getFullTableInfo } from "@/lib/api";
import { listViews, getViewSchema } from "@/lib/views-api";
import type { ViewSummary } from "@/types/views";
import { useDraggable } from "@dnd-kit/core";
import { CatalogTree, DRAG_TYPES, DragTableData, QueryMode } from "./types";
import { useAuth } from "@/components/auth/auth-provider";
import { SelectFieldsDialog } from "./select-fields-dialog";
import { TreeSkeleton } from "@/components/ui/loading-skeletons";

interface TableTreeProps {
  onTableClick?: (domain: string, database: string, table: string) => void;
  onTableDoubleClick?: (domain: string, database: string, table: string) => void;
  onGenerateQuery?: (query: string) => void;
  onFieldClick?: (domain: string, database: string, table: string, fieldName: string) => void;
  mode?: QueryMode;
  onModeChange?: (mode: QueryMode) => void;
}

// Table schema cache for tooltips
interface TableMetaCache {
  [key: string]: {
    rowCount?: number;
    columnCount?: number;
    columns?: Array<{ name: string; type: string }>;
    loading: boolean;
  };
}

// Maximum views to load in tree - covers most use cases while keeping initial load fast
const MAX_VIEWS_IN_TREE = 1000;

// Field type icon component
function FieldTypeIcon({ type }: { type: string }) {
  const normalizedType = type.toLowerCase();

  if (normalizedType.includes("string") || normalizedType.includes("varchar") || normalizedType.includes("char") || normalizedType.includes("text")) {
    return <Type className="h-3 w-3 text-green-500" />;
  }
  if (normalizedType.includes("int") || normalizedType.includes("long") || normalizedType.includes("short") || normalizedType.includes("decimal") || normalizedType.includes("float") || normalizedType.includes("double") || normalizedType.includes("number") || normalizedType.includes("numeric")) {
    return <Hash className="h-3 w-3 text-blue-500" />;
  }
  if (normalizedType.includes("timestamp") || normalizedType.includes("datetime")) {
    return <Clock className="h-3 w-3 text-purple-500" />;
  }
  if (normalizedType.includes("date")) {
    return <Calendar className="h-3 w-3 text-orange-500" />;
  }
  if (normalizedType.includes("bool")) {
    return <ToggleLeft className="h-3 w-3 text-pink-500" />;
  }
  if (normalizedType.includes("binary") || normalizedType.includes("bytes")) {
    return <Binary className="h-3 w-3 text-gray-500" />;
  }
  if (normalizedType.includes("array") || normalizedType.includes("list")) {
    return <List className="h-3 w-3 text-cyan-500" />;
  }
  return <FileText className="h-3 w-3 text-muted-foreground" />;
}

// Get database icon color based on quality tier
function getDatabaseIconColor(quality?: string): string {
  switch (quality) {
    case "bronze":
      return "text-amber-500";
    case "silver":
      return "text-slate-400";
    case "gold":
      return "text-yellow-500";
    default:
      return "text-yellow-500"; // Default yellow for unknown tiers
  }
}

// Draggable table item component
function DraggableTableItem({
  domain,
  database,
  table,
  onTableClick,
  onTableDoubleClick,
  onGenerateQuery,
  onSelectFields,
  draggable,
  tableMeta,
}: {
  domain: string;
  database: string;
  table: string;
  onTableClick?: (domain: string, database: string, table: string) => void;
  onTableDoubleClick?: (domain: string, database: string, table: string) => void;
  onGenerateQuery?: (query: string) => void;
  onSelectFields?: (identifier: string, columns: Array<{ name: string; type: string }>) => void;
  draggable?: boolean;
  tableMeta?: TableMetaCache[string];
}) {
  const fullName = `${domain}.${database}.${table}`;

  const { attributes, listeners, setNodeRef, isDragging } = useDraggable({
    id: `tree-table-${fullName}`,
    data: {
      type: DRAG_TYPES.TABLE,
      domain,
      database,
      table,
      fullName,
    } as DragTableData,
    disabled: !draggable,
  });

  const tooltipContent = useMemo(() => {
    if (!tableMeta) {
      return (
        <div className="space-y-1">
          <p className="font-semibold">{fullName}</p>
          <p className="text-muted-foreground text-[10px]">Hover to load info</p>
        </div>
      );
    }
    if (tableMeta.loading) {
      return (
        <div className="space-y-1">
          <p className="font-semibold">{fullName}</p>
          <p className="text-muted-foreground text-[10px]">Loading...</p>
        </div>
      );
    }
    return (
      <div className="space-y-1 min-w-[200px]">
        <p className="font-semibold">{table}</p>
        <p className="text-[10px] text-muted-foreground">{fullName}</p>
        <div className="flex gap-4 mt-1">
          {tableMeta.rowCount !== undefined && (
            <div>
              <span className="text-muted-foreground">Rows:</span>{" "}
              <span className="font-medium">{tableMeta.rowCount.toLocaleString()}</span>
            </div>
          )}
          {tableMeta.columnCount !== undefined && (
            <div>
              <span className="text-muted-foreground">Columns:</span>{" "}
              <span className="font-medium">{tableMeta.columnCount}</span>
            </div>
          )}
        </div>
        {tableMeta.columns && tableMeta.columns.length > 0 && (
          <div className="mt-2 space-y-0.5 max-h-40 overflow-y-auto">
            {tableMeta.columns.slice(0, 8).map((col) => (
              <div key={col.name} className="flex items-center gap-1.5 text-[10px]">
                <FieldTypeIcon type={col.type} />
                <span className="font-mono truncate">{col.name}</span>
                <span className="text-muted-foreground">({col.type})</span>
              </div>
            ))}
            {tableMeta.columns.length > 8 && (
              <p className="text-[10px] text-muted-foreground">
                +{tableMeta.columns.length - 8} more columns
              </p>
            )}
          </div>
        )}
      </div>
    );
  }, [tableMeta, table, fullName]);

  // Standard SQL format: catalog.namespace.table
  const tableIdentifier = `${domain}.${database}.${table}`;

  return (
    <ContextMenu>
      <ContextMenuTrigger asChild>
        <div>
          <Tooltip delayDuration={300}>
            <TooltipTrigger asChild>
              <button
                ref={setNodeRef}
                onClick={() => onTableClick?.(domain, database, table)}
                onDoubleClick={() => onTableDoubleClick?.(domain, database, table)}
                className={`flex items-center gap-2 w-full px-2 py-1 rounded text-left text-sm hover:bg-accent ${
                  isDragging ? "opacity-50" : ""
                }`}
                {...(draggable ? { ...attributes, ...listeners } : {})}
              >
                {draggable && (
                  <GripVertical className="h-3 w-3 text-muted-foreground cursor-grab" />
                )}
                <Table2 className="h-3.5 w-3.5 flex-shrink-0" />
                <span className="truncate">{table}</span>
              </button>
            </TooltipTrigger>
            <TooltipContent side="right" className="bg-popover text-popover-foreground border">
              {tooltipContent}
            </TooltipContent>
          </Tooltip>
        </div>
      </ContextMenuTrigger>
      <ContextMenuContent className="w-56">
        <ContextMenuItem
          onClick={() => onGenerateQuery?.(`SELECT *\nFROM ${tableIdentifier}\nLIMIT 1000`)}
        >
          SELECT * FROM {table}
        </ContextMenuItem>
        <ContextMenuItem
          onClick={() => onGenerateQuery?.(`SELECT COUNT(*)\nFROM ${tableIdentifier}`)}
        >
          SELECT COUNT(*) FROM {table}
        </ContextMenuItem>
        <ContextMenuSeparator />
        <ContextMenuItem
          onClick={() => onGenerateQuery?.(`SELECT\n  *\nFROM ${tableIdentifier}\nWHERE 1=1\nLIMIT 1000`)}
        >
          SELECT with WHERE template
        </ContextMenuItem>
        <ContextMenuItem
          onClick={() => onGenerateQuery?.(`SELECT\n  column1,\n  column2\nFROM ${tableIdentifier}\nGROUP BY column1\nORDER BY column1`)}
        >
          SELECT with GROUP BY template
        </ContextMenuItem>
        <ContextMenuSeparator />
        <ContextMenuItem
          onClick={() => {
            if (tableMeta?.columns && tableMeta.columns.length > 0) {
              onSelectFields?.(tableIdentifier, tableMeta.columns);
            }
          }}
          disabled={!tableMeta?.columns || tableMeta.columns.length === 0}
        >
          Select Fields...
        </ContextMenuItem>
      </ContextMenuContent>
    </ContextMenu>
  );
}

// Draggable view item component
function DraggableViewItem({
  domain,
  database,
  view,
  onTableClick,
  onTableDoubleClick,
  onGenerateQuery,
  draggable,
}: {
  domain: string;
  database: string;
  view: string;
  onTableClick?: (domain: string, database: string, table: string) => void;
  onTableDoubleClick?: (domain: string, database: string, table: string) => void;
  onGenerateQuery?: (query: string) => void;
  draggable?: boolean;
}) {
  const fullName = `${domain}.${database}.${view}`;

  const { attributes, listeners, setNodeRef, isDragging } = useDraggable({
    id: `tree-view-${fullName}`,
    data: {
      type: DRAG_TYPES.VIEW,
      domain,
      database,
      view,
      fullName,
    },
    disabled: !draggable,
  });

  // Standard SQL format: catalog.namespace.view
  const viewIdentifier = `${domain}.${database}.${view}`;

  return (
    <ContextMenu>
      <ContextMenuTrigger asChild>
        <div>
          <Tooltip delayDuration={300}>
            <TooltipTrigger asChild>
              <button
                ref={setNodeRef}
                onClick={() => onTableClick?.(domain, database, view)}
                onDoubleClick={() => onTableDoubleClick?.(domain, database, view)}
                className={`flex items-center gap-2 w-full px-2 py-1 rounded text-left text-sm hover:bg-accent ${
                  isDragging ? "opacity-50" : ""
                }`}
                {...(draggable ? { ...attributes, ...listeners } : {})}
              >
                {draggable && (
                  <GripVertical className="h-3 w-3 text-muted-foreground cursor-grab" />
                )}
                <Eye className="h-3.5 w-3.5 flex-shrink-0 text-purple-500" />
                <span className="truncate">{view}</span>
              </button>
            </TooltipTrigger>
            <TooltipContent side="right" className="bg-popover text-popover-foreground border">
              <div className="space-y-1">
                <p className="font-semibold">{view}</p>
                <p className="text-[10px] text-muted-foreground">{fullName}</p>
                <p className="text-[10px] text-purple-500">Saved View</p>
              </div>
            </TooltipContent>
          </Tooltip>
        </div>
      </ContextMenuTrigger>
      <ContextMenuContent className="w-56">
        <ContextMenuItem
          onClick={() => onGenerateQuery?.(`SELECT *\nFROM ${viewIdentifier}\nLIMIT 1000`)}
        >
          SELECT * FROM {view}
        </ContextMenuItem>
        <ContextMenuItem
          onClick={() => onGenerateQuery?.(`SELECT COUNT(*)\nFROM ${viewIdentifier}`)}
        >
          SELECT COUNT(*) FROM {view}
        </ContextMenuItem>
        <ContextMenuSeparator />
        <ContextMenuItem
          onClick={() => onGenerateQuery?.(`SELECT\n  *\nFROM ${viewIdentifier}\nWHERE 1=1\nLIMIT 1000`)}
        >
          SELECT with WHERE template
        </ContextMenuItem>
      </ContextMenuContent>
    </ContextMenu>
  );
}

export function TableTree({ onTableClick, onTableDoubleClick, onGenerateQuery, onFieldClick, mode, onModeChange }: TableTreeProps) {
  const { user, isLoading: authLoading } = useAuth();
  const [tree, setTree] = useState<CatalogTree>({});
  const [loading, setLoading] = useState(true);
  const [searchQuery, setSearchQuery] = useState("");
  const [expandedDomains, setExpandedDomains] = useState<Set<string>>(new Set());
  const [expandedDatabases, setExpandedDatabases] = useState<Set<string>>(new Set());
  const [expandedTables, setExpandedTables] = useState<Set<string>>(new Set());
  const [expandedViews, setExpandedViews] = useState<Set<string>>(new Set());
  const [tableMeta, setTableMeta] = useState<TableMetaCache>({});
  const viewIdMapRef = useRef<Map<string, string>>(new Map());

  // Select Fields dialog state
  const [selectFieldsOpen, setSelectFieldsOpen] = useState(false);
  const [selectFieldsTarget, setSelectFieldsTarget] = useState<{
    identifier: string;
    columns: Array<{ name: string; type: string }>;
  } | null>(null);

  // Reload catalog when auth state changes (user logs in/out)
  useEffect(() => {
    if (!authLoading) {
      loadCatalog();
    }
  }, [user?.id, authLoading]);

  async function loadCatalog() {
    setLoading(true);

    // Load catalog tree and views in parallel
    const [treeResult, viewsResult] = await Promise.all([
      getCatalogTree(),
      listViews({ limit: MAX_VIEWS_IN_TREE })
    ]);

    if (treeResult.data) {
      // Initialize tree with empty views arrays
      const treeWithViews: CatalogTree = {};
      for (const [catalog, data] of Object.entries(treeResult.data.tree)) {
        treeWithViews[catalog] = {
          namespaces: {}
        };
        for (const [namespace, nsData] of Object.entries(data.namespaces)) {
          treeWithViews[catalog].namespaces[namespace] = {
            ...nsData,
            views: []
          };
        }
      }

      // Add views to tree and build view ID map
      const newViewIdMap = new Map<string, string>();
      if (viewsResult.data?.views) {
        for (const view of viewsResult.data.views) {
          // Ensure catalog exists in tree
          if (!treeWithViews[view.catalog]) {
            treeWithViews[view.catalog] = { namespaces: {} };
          }
          // Ensure namespace exists in tree
          if (!treeWithViews[view.catalog].namespaces[view.namespace]) {
            treeWithViews[view.catalog].namespaces[view.namespace] = {
              tables: [],
              views: []
            };
          }
          // Add view to namespace
          if (!treeWithViews[view.catalog].namespaces[view.namespace].views.includes(view.name)) {
            treeWithViews[view.catalog].namespaces[view.namespace].views.push(view.name);
          }
          // Map view identifier to its ID for schema lookups
          newViewIdMap.set(`${view.catalog}.${view.namespace}.${view.name}`, view.id);
        }
      }
      viewIdMapRef.current = newViewIdMap;

      setTree(treeWithViews);

      // Auto-expand first domain if there's only one
      const domains = Object.keys(treeWithViews);
      if (domains.length === 1) {
        setExpandedDomains(new Set([domains[0]]));
        // Auto-expand first namespace too
        const namespaces = Object.keys(treeWithViews[domains[0]].namespaces);
        if (namespaces.length === 1) {
          setExpandedDatabases(new Set([`${domains[0]}.${namespaces[0]}`]));
        }
      }
    }
    setLoading(false);
  }

  // Load table metadata on hover for tooltips
  const loadTableMeta = useCallback(async (domain: string, database: string, table: string) => {
    const key = `${domain}.${database}.${table}`;
    if (tableMeta[key] && !tableMeta[key].loading) return; // Already loaded
    if (tableMeta[key]?.loading) return; // Currently loading

    setTableMeta((prev) => ({
      ...prev,
      [key]: { loading: true },
    }));

    try {
      const result = await getFullTableInfo(domain, database, table);
      if (result.data) {
        setTableMeta((prev) => ({
          ...prev,
          [key]: {
            loading: false,
            columnCount: result.data!.schema.length,
            columns: result.data!.schema.map((c) => ({ name: c.name, type: c.type })),
            rowCount: result.data!.snapshots?.[0]?.summary?.["total-records"]
              ? parseInt(result.data!.snapshots[0].summary["total-records"], 10)
              : undefined,
          },
        }));
      } else {
        setTableMeta((prev) => ({
          ...prev,
          [key]: { loading: false },
        }));
      }
    } catch {
      setTableMeta((prev) => ({
        ...prev,
        [key]: { loading: false },
      }));
    }
  }, [tableMeta]);

  // Handler for opening Select Fields dialog
  const handleSelectFields = useCallback((identifier: string, columns: Array<{ name: string; type: string }>) => {
    setSelectFieldsTarget({ identifier, columns });
    setSelectFieldsOpen(true);
  }, []);

  function toggleDomain(domain: string, e: React.MouseEvent) {
    e.stopPropagation();
    const newExpanded = new Set(expandedDomains);
    if (newExpanded.has(domain)) {
      newExpanded.delete(domain);
    } else {
      newExpanded.add(domain);
    }
    setExpandedDomains(newExpanded);
  }

  function toggleDatabase(key: string, e: React.MouseEvent) {
    e.stopPropagation();
    const newExpanded = new Set(expandedDatabases);
    if (newExpanded.has(key)) {
      newExpanded.delete(key);
    } else {
      newExpanded.add(key);
    }
    setExpandedDatabases(newExpanded);
  }

  function toggleTable(key: string, e: React.MouseEvent) {
    e.stopPropagation();
    const newExpanded = new Set(expandedTables);
    if (newExpanded.has(key)) {
      newExpanded.delete(key);
    } else {
      newExpanded.add(key);
      // Load table schema when expanding
      const [domain, database, table] = key.split(".");
      loadTableMeta(domain, database, table);
    }
    setExpandedTables(newExpanded);
  }

  // Load view schema on expand
  const loadViewMeta = useCallback(async (domain: string, database: string, view: string) => {
    const key = `view:${domain}.${database}.${view}`;
    if (tableMeta[key] && !tableMeta[key].loading) return;
    if (tableMeta[key]?.loading) return;

    const viewId = viewIdMapRef.current.get(`${domain}.${database}.${view}`);
    if (!viewId) return;

    setTableMeta((prev) => ({
      ...prev,
      [key]: { loading: true },
    }));

    try {
      const result = await getViewSchema(viewId);
      if (result.data) {
        setTableMeta((prev) => ({
          ...prev,
          [key]: {
            loading: false,
            columnCount: result.data!.length,
            columns: result.data!.map((c) => ({ name: c.name, type: c.type })),
          },
        }));
      } else {
        setTableMeta((prev) => ({
          ...prev,
          [key]: { loading: false },
        }));
      }
    } catch {
      setTableMeta((prev) => ({
        ...prev,
        [key]: { loading: false },
      }));
    }
  }, [tableMeta]);

  function toggleView(key: string, domain: string, database: string, view: string, e: React.MouseEvent) {
    e.stopPropagation();
    const newExpanded = new Set(expandedViews);
    if (newExpanded.has(key)) {
      newExpanded.delete(key);
    } else {
      newExpanded.add(key);
      loadViewMeta(domain, database, view);
    }
    setExpandedViews(newExpanded);
  }

  // Filter tree based on search query
  const filteredTree = useMemo(() => {
    if (!searchQuery.trim()) return tree;

    const query = searchQuery.toLowerCase();
    const filtered: CatalogTree = {};

    for (const [domain, domainData] of Object.entries(tree)) {
      const filteredNamespaces: CatalogTree[string]["namespaces"] = {};

      for (const [namespace, nsData] of Object.entries(domainData.namespaces)) {
        const filteredTables = nsData.tables.filter(
          (table) =>
            table.toLowerCase().includes(query) ||
            namespace.toLowerCase().includes(query) ||
            domain.toLowerCase().includes(query)
        );

        const filteredViews = (nsData.views || []).filter(
          (view) =>
            view.toLowerCase().includes(query) ||
            namespace.toLowerCase().includes(query) ||
            domain.toLowerCase().includes(query)
        );

        if (filteredTables.length > 0 || filteredViews.length > 0) {
          filteredNamespaces[namespace] = {
            ...nsData,
            tables: filteredTables,
            views: filteredViews,
          };
        }
      }

      if (Object.keys(filteredNamespaces).length > 0) {
        filtered[domain] = { namespaces: filteredNamespaces };
      }
    }

    return filtered;
  }, [tree, searchQuery]);

  // Auto-expand filtered results
  useEffect(() => {
    if (searchQuery.trim()) {
      const newExpandedDomains = new Set<string>();
      const newExpandedDatabases = new Set<string>();

      for (const domain of Object.keys(filteredTree)) {
        newExpandedDomains.add(domain);
        for (const namespace of Object.keys(filteredTree[domain].namespaces)) {
          newExpandedDatabases.add(`${domain}.${namespace}`);
        }
      }

      setExpandedDomains(newExpandedDomains);
      setExpandedDatabases(newExpandedDatabases);
    }
  }, [filteredTree, searchQuery]);

  if (loading) {
    return (
      <Card className="w-60 lg:w-72 flex-shrink-0 flex flex-col h-full">
        <CardHeader className="flex-shrink-0">
          <CardTitle className="flex items-center gap-2 text-base">
            <Database className="h-5 w-5" />
            Tables
          </CardTitle>
        </CardHeader>
        <CardContent>
          <TreeSkeleton />
        </CardContent>
      </Card>
    );
  }

  return (
    <TooltipProvider>
      <Card className="w-60 lg:w-72 flex-shrink-0 flex flex-col h-full min-h-0">
        <CardHeader className="flex-shrink-0 pb-2">
          <div className="flex items-center justify-between">
            <CardTitle className="flex items-center gap-2 text-base">
              <Database className="h-5 w-5" />
              Tables
            </CardTitle>
            {mode && onModeChange && (
              <Tabs value={mode} onValueChange={(v) => onModeChange(v as QueryMode)}>
                <TabsList className="h-7">
                  <TabsTrigger value="sql" className="text-xs px-2 h-5">
                    <Search className="h-3 w-3 mr-1" />
                    SQL
                  </TabsTrigger>
                  <TabsTrigger value="visual" className="text-xs px-2 h-5">
                    <Wand2 className="h-3 w-3 mr-1" />
                    Visual
                  </TabsTrigger>
                </TabsList>
              </Tabs>
            )}
          </div>
        </CardHeader>
        <CardContent className="flex-1 overflow-hidden flex flex-col gap-2 min-h-0">
          {/* Search input */}
          <div className="relative">
            <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
            <Input
              placeholder="Search tables..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="pl-8 h-9 text-sm"
            />
          </div>

          <ScrollArea className="flex-1 min-h-0">
            {Object.keys(filteredTree).length === 0 ? (
              <div className="text-center py-8 text-muted-foreground text-sm">
                {searchQuery ? "No tables match your search" : "No tables found. Use the Ingestion tab to add data."}
              </div>
            ) : (
              <div className="space-y-0.5">
                {Object.entries(filteredTree)
                  .sort(([a], [b]) => a.localeCompare(b))
                  .map(([domain, data]) => (
                  <div key={domain}>
                    {/* Domain */}
                    <button
                      onClick={(e) => toggleDomain(domain, e)}
                      className="flex items-center gap-2 w-full px-2 py-1.5 rounded text-left hover:bg-accent"
                    >
                      <span className="hover:bg-accent/50 rounded p-0.5">
                        {expandedDomains.has(domain) ? (
                          <ChevronDown className="h-4 w-4" />
                        ) : (
                          <ChevronRight className="h-4 w-4" />
                        )}
                      </span>
                      <Folder className="h-4 w-4 text-blue-500" />
                      <span className="font-medium text-sm">{domain}</span>
                    </button>

                    {expandedDomains.has(domain) && (
                      <div className="ml-4">
                        {Object.entries(data.namespaces)
                          .sort(([a], [b]) => a.localeCompare(b))
                          .map(([namespace, nsData]) => {
                          const nsKey = `${domain}.${namespace}`;
                          // Try to get quality from namespace name pattern
                          const quality = nsData.quality ||
                            (namespace.includes("sandbox") ? "sandbox" :
                             namespace.includes("bronze") ? "bronze" :
                             namespace.includes("silver") ? "silver" :
                             namespace.includes("gold") ? "gold" : undefined);
                          return (
                            <div key={nsKey}>
                              {/* Namespace */}
                              <button
                                onClick={(e) => toggleDatabase(nsKey, e)}
                                className="flex items-center gap-2 w-full px-2 py-1.5 rounded text-left hover:bg-accent"
                              >
                                <span className="hover:bg-accent/50 rounded p-0.5">
                                  {expandedDatabases.has(nsKey) ? (
                                    <ChevronDown className="h-4 w-4" />
                                  ) : (
                                    <ChevronRight className="h-4 w-4" />
                                  )}
                                </span>
                                {quality === "sandbox" ? (
                                  <Hammer className="h-4 w-4 text-purple-500" />
                                ) : (
                                  <Database className={`h-4 w-4 ${getDatabaseIconColor(quality)}`} />
                                )}
                                <span className="text-sm">{namespace}</span>
                              </button>

                              {/* Tables and Views */}
                              {expandedDatabases.has(nsKey) && (
                                <div className="ml-4 space-y-0.5">
                                  {/* Tables */}
                                  {[...nsData.tables].sort((a, b) => a.localeCompare(b)).map((table) => {
                                    const tableKey = `${domain}.${namespace}.${table}`;
                                    return (
                                      <div key={tableKey}>
                                        {/* Table with expand/collapse for fields */}
                                        <div className="flex items-center">
                                          <button
                                            onClick={(e) => toggleTable(tableKey, e)}
                                            className="p-0.5 hover:bg-accent/50 rounded"
                                          >
                                            {expandedTables.has(tableKey) ? (
                                              <ChevronDown className="h-3 w-3" />
                                            ) : (
                                              <ChevronRight className="h-3 w-3" />
                                            )}
                                          </button>
                                          <div
                                            className="flex-1"
                                            onMouseEnter={() => loadTableMeta(domain, namespace, table)}
                                          >
                                            <DraggableTableItem
                                              domain={domain}
                                              database={namespace}
                                              table={table}
                                              onTableClick={onTableClick}
                                              onTableDoubleClick={onTableDoubleClick}
                                              onGenerateQuery={onGenerateQuery}
                                              onSelectFields={handleSelectFields}
                                              draggable={true}
                                              tableMeta={tableMeta[tableKey]}
                                            />
                                          </div>
                                        </div>

                                        {/* Fields (when table is expanded) */}
                                        {expandedTables.has(tableKey) && tableMeta[tableKey]?.columns && (
                                          <div className="ml-8 space-y-0.5 py-1">
                                            {tableMeta[tableKey].columns!.map((col) => (
                                              <button
                                                key={col.name}
                                                onClick={() => onFieldClick?.(domain, namespace, table, col.name)}
                                                className="flex items-center gap-2 px-2 py-0.5 text-xs text-muted-foreground hover:bg-accent hover:text-accent-foreground rounded w-full text-left cursor-pointer"
                                                title={`Click to add ${col.name} to SELECT`}
                                              >
                                                <FieldTypeIcon type={col.type} />
                                                <span className="font-mono truncate">{col.name}</span>
                                                <span className="text-[10px]">({col.type})</span>
                                              </button>
                                            ))}
                                          </div>
                                        )}
                                      </div>
                                    );
                                  })}

                                  {/* Views */}
                                  {(nsData.views || []).sort((a, b) => a.localeCompare(b)).map((view) => {
                                    const viewKey = `${domain}.${namespace}.view.${view}`;
                                    const viewMetaKey = `view:${domain}.${namespace}.${view}`;
                                    return (
                                      <div key={viewKey}>
                                        <div className="flex items-center">
                                          <button
                                            onClick={(e) => toggleView(viewKey, domain, namespace, view, e)}
                                            className="p-0.5 hover:bg-accent/50 rounded"
                                          >
                                            {expandedViews.has(viewKey) ? (
                                              <ChevronDown className="h-3 w-3" />
                                            ) : (
                                              <ChevronRight className="h-3 w-3" />
                                            )}
                                          </button>
                                          <div className="flex-1">
                                            <DraggableViewItem
                                              domain={domain}
                                              database={namespace}
                                              view={view}
                                              onTableClick={onTableClick}
                                              onTableDoubleClick={onTableDoubleClick}
                                              onGenerateQuery={onGenerateQuery}
                                              draggable={true}
                                            />
                                          </div>
                                        </div>

                                        {/* View fields (when expanded) */}
                                        {expandedViews.has(viewKey) && tableMeta[viewMetaKey]?.columns && (
                                          <div className="ml-8 space-y-0.5 py-1">
                                            {tableMeta[viewMetaKey].columns!.map((col) => (
                                              <button
                                                key={col.name}
                                                onClick={() => onFieldClick?.(domain, namespace, view, col.name)}
                                                className="flex items-center gap-2 px-2 py-0.5 text-xs text-muted-foreground hover:bg-accent hover:text-accent-foreground rounded w-full text-left cursor-pointer"
                                                title={`Click to add ${col.name} to SELECT`}
                                              >
                                                <FieldTypeIcon type={col.type} />
                                                <span className="font-mono truncate">{col.name}</span>
                                                <span className="text-[10px]">({col.type})</span>
                                              </button>
                                            ))}
                                          </div>
                                        )}
                                      </div>
                                    );
                                  })}
                                </div>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </ScrollArea>
        </CardContent>
      </Card>

      {/* Select Fields Dialog */}
      {selectFieldsTarget && (
        <SelectFieldsDialog
          open={selectFieldsOpen}
          onOpenChange={setSelectFieldsOpen}
          tableName={selectFieldsTarget.identifier}
          columns={selectFieldsTarget.columns}
          onInsert={(sql) => onGenerateQuery?.(sql)}
        />
      )}
    </TooltipProvider>
  );
}
