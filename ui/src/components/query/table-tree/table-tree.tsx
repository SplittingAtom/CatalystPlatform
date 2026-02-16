"use client";

import { useState, useEffect, useMemo, useCallback, useRef } from "react";
import {
  ChevronRight,
  ChevronDown,
  Database,
  Folder,
  Hammer,
  Search,
  Wand2,
} from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import { TooltipProvider } from "@/components/ui/tooltip";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { getCatalogTree, getFullTableInfo } from "@/lib/api";
import { listViews, getViewSchema } from "@/lib/views-api";
import { CatalogTree, QueryMode } from "../types";
import { useAuth } from "@/components/auth/auth-provider";
import { SelectFieldsDialog } from "../select-fields-dialog";
import { TreeSkeleton } from "@/components/ui/loading-skeletons";
import type { TableTreeProps, TableMetaCache } from "./types";
import { MAX_VIEWS_IN_TREE } from "./constants";
import { FieldTypeIcon } from "./field-type-icon";
import { DraggableTableItem } from "./draggable-table-item";
import { DraggableViewItem } from "./draggable-view-item";
import { FileDropZone } from "../file-drop-zone";
import { FileImportDialog } from "../file-import-dialog";

export function TableTree({ onTableClick, onTableDoubleClick, onGenerateQuery, onFieldClick, mode, onModeChange, onImportComplete }: TableTreeProps) {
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

  // File import state
  const [importFile, setImportFile] = useState<File | null>(null);
  const [importDialogOpen, setImportDialogOpen] = useState(false);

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

  // File import handlers
  const handleFileSelected = useCallback((file: File) => {
    setImportFile(file);
    setImportDialogOpen(true);
  }, []);

  const handleImportComplete = useCallback((tableIdentifier: string, rowCount: number) => {
    setImportDialogOpen(false);
    setImportFile(null);
    loadCatalog();
    onImportComplete?.(tableIdentifier, rowCount);
  }, [onImportComplete]);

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
                                  <Database className={`h-4 w-4 ${
                                    quality === "bronze" ? "text-amber-500" :
                                    quality === "silver" ? "text-slate-400" :
                                    "text-yellow-500"
                                  }`} />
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

          {/* File drop zone */}
          <FileDropZone onFileSelected={handleFileSelected} />
        </CardContent>
      </Card>

      {/* File Import Dialog */}
      <FileImportDialog
        open={importDialogOpen}
        onOpenChange={setImportDialogOpen}
        file={importFile}
        onImportComplete={handleImportComplete}
      />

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
