"use client";

import { useState, useEffect, useCallback, useMemo } from "react";
import { Boxes, ChevronRight, ChevronDown, Database, Table2, Folder, Clock, FileText, KeyRound, Layers, Copy, Check, Eye, HardDrive, Plus, Edit, Trash2, History, RotateCcw, Search, X, Rows3 } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Input } from "@/components/ui/input";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import {
  getCatalogInfo,
  getCatalogStorage,
  getNamespaceInfo,
  getFullTableInfo,
  getTablePartitionSpec,
  logWorkload,
  CatalogInfo,
  CatalogStorageInfo,
  NamespaceInfo,
  FullTableInfo,
} from "@/lib/api";
import { listPolicies } from "@/lib/data-policies-api";
import { getFeatureBadges } from "@/lib/api/features";
import type { FeatureBadge } from "@/types/features";
import type { DataPolicy } from "@/types/data-policies";
import type { ViewSummary } from "@/types/views";
import { useCatalogData, type CatalogTree, type ViewCache } from "@/hooks/use-catalog-data";
import type { ColumnDefinition, SnapshotInfo, PartitionSpec } from "@/types/tables";
import { useAuth } from "@/components/auth/auth-provider";
import { NodePoliciesSection } from "./node-policies-section";
import { ErdSection } from "./erd/erd-section";
import {
  AddColumnDialog,
  EditColumnDialog,
  DropColumnDialog,
  SchemaHistoryDialog,
  DeleteRowsDialog,
  RollbackDialog,
  UpdateRowsDialog,
  TimeTravelViewer,
} from "@/components/tables";
import { TreeSkeleton, DetailPanelSkeleton } from "@/components/ui/loading-skeletons";
import { DataPreviewTab } from "./data-preview-tab";
import { TableFeaturesTab } from "./features-tab";
import { useArrowExportFlag } from "./hooks/use-arrow-export-flag";
import { ArrowExportButton } from "./arrow-export-button";

// CatalogTree and ViewCache types imported from use-catalog-data hook

// Quality tier colors: bronze (orange/amber), silver (gray), gold (yellow)
// These classes must be listed explicitly for Tailwind to include them:
// text-amber-500 text-slate-400 text-yellow-500
const QUALITY_COLORS = {
  gold: "text-yellow-500",
  silver: "text-slate-400",
  bronze: "text-amber-500",
} as const;

function getQualityColor(quality?: string): string {
  const tier = quality?.toLowerCase() as keyof typeof QUALITY_COLORS;
  return QUALITY_COLORS[tier] || QUALITY_COLORS.bronze;
}

type SelectionType = "none" | "catalog" | "namespace" | "table" | "view";

interface Selection {
  type: SelectionType;
  catalog?: string;
  namespace?: string;
  table?: string;
  view?: string;
}

function formatTimestamp(ms: number | null | undefined): string {
  if (!ms) return "N/A";
  return new Date(ms).toLocaleString();
}

function formatBytes(bytes: string | undefined): string {
  if (!bytes) return "N/A";
  const num = parseInt(bytes, 10);
  if (isNaN(num)) return bytes;
  const units = ["B", "KB", "MB", "GB", "TB"];
  let unitIndex = 0;
  let size = num;
  while (size >= 1024 && unitIndex < units.length - 1) {
    size /= 1024;
    unitIndex++;
  }
  return `${size.toFixed(1)} ${units[unitIndex]}`;
}

export function CatalogTab({ onNavigateToQuery }: { onNavigateToQuery?: (sql: string) => void } = {}) {
  const { user, isLoading: authLoading, canRead: userCanRead, canWrite: userCanWrite } = useAuth();
  const { tree, viewCache, loading, refresh: refreshCatalog } = useCatalogData();
  const { enabled: arrowExportEnabled } = useArrowExportFlag();

  // Data policies state
  const [policies, setPolicies] = useState<DataPolicy[]>([]);
  const canReadPolicies = userCanRead("shield");
  const canWritePolicies = userCanWrite("shield");

  useEffect(() => {
    if (authLoading || !canReadPolicies) return;
    listPolicies()
      .then((result) => {
        if (result.data) {
          setPolicies(result.data.policies);
        }
      })
      .catch(() => {
        // Non-critical: policies section will show empty state
      });
  }, [authLoading, canReadPolicies]);
  // Feature-view badges keyed by full "catalog.namespace.table" identifier
  const [featureBadges, setFeatureBadges] = useState<Map<string, FeatureBadge>>(new Map());

  const refreshFeatureBadges = useCallback(async () => {
    const result = await getFeatureBadges();
    if (result.data) {
      setFeatureBadges(new Map(result.data.badges.map((b) => [b.table, b])));
    }
    // Errors are non-critical: badges simply don't render
  }, []);

  // Fetch badges on mount and whenever the catalog tree refreshes
  useEffect(() => {
    refreshFeatureBadges();
  }, [refreshFeatureBadges, tree]);

  const [expandedCatalogs, setExpandedCatalogs] = useState<Set<string>>(new Set());
  const [expandedNamespaces, setExpandedNamespaces] = useState<Set<string>>(new Set());
  const [searchQuery, setSearchQuery] = useState("");

  // Selection state
  const [selection, setSelection] = useState<Selection>({ type: "none" });
  const [catalogInfo, setCatalogInfo] = useState<CatalogInfo | null>(null);
  const [catalogStorage, setCatalogStorage] = useState<CatalogStorageInfo | null>(null);
  const [storageLoading, setStorageLoading] = useState(false);
  const [namespaceInfo, setNamespaceInfo] = useState<NamespaceInfo | null>(null);
  const [tableInfo, setTableInfo] = useState<FullTableInfo | null>(null);
  const [partitionSpec, setPartitionSpec] = useState<PartitionSpec | null>(null);
  const [selectedView, setSelectedView] = useState<ViewSummary | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);

  // Catalog data is loaded by useCatalogData() hook (auto-reloads on auth change)

  async function selectCatalog(catalogName: string) {
    setSelection({ type: "catalog", catalog: catalogName });
    setDetailLoading(true);
    setCatalogInfo(null);
    setCatalogStorage(null);
    setStorageLoading(true);
    setNamespaceInfo(null);
    setTableInfo(null);
    setSelectedView(null);

    // Fetch catalog info immediately, storage in background
    const result = await getCatalogInfo(catalogName);
    if (result.data) {
      setCatalogInfo(result.data);
    }
    setDetailLoading(false);

    // Fetch storage in background (don't block UI)
    getCatalogStorage(catalogName).then((storageResult) => {
      if (storageResult.data) {
        setCatalogStorage(storageResult.data);
      }
      setStorageLoading(false);
    }).catch(() => {
      setStorageLoading(false);
    });
  }

  async function selectNamespace(catalogName: string, namespaceName: string) {
    setSelection({ type: "namespace", catalog: catalogName, namespace: namespaceName });
    setDetailLoading(true);
    setCatalogInfo(null);
    setCatalogStorage(null);
    setNamespaceInfo(null);
    setTableInfo(null);
    setSelectedView(null);

    logWorkload("catalog", "namespace_selected", { catalog: catalogName, namespace: namespaceName });

    const result = await getNamespaceInfo(catalogName, namespaceName);
    if (result.data) {
      setNamespaceInfo(result.data);
    }
    setDetailLoading(false);
  }

  async function selectTable(catalogName: string, namespaceName: string, table: string) {
    setSelection({ type: "table", catalog: catalogName, namespace: namespaceName, table });
    setDetailLoading(true);
    setCatalogInfo(null);
    setCatalogStorage(null);
    setNamespaceInfo(null);
    setTableInfo(null);
    setPartitionSpec(null);
    setSelectedView(null);

    logWorkload("catalog", "table_selected", { table: `${catalogName}.${namespaceName}.${table}` });

    // Fetch table info and partition spec in parallel
    const namespace = `${catalogName}.${namespaceName}`;
    const [tableResult, partitionResult] = await Promise.all([
      getFullTableInfo(catalogName, namespaceName, table),
      getTablePartitionSpec(namespace, table),
    ]);

    if (tableResult.data) {
      setTableInfo(tableResult.data);
    }
    if (partitionResult.data) {
      setPartitionSpec(partitionResult.data);
    }
    setDetailLoading(false);
  }

  function selectView(catalogName: string, namespaceName: string, view: string) {
    setSelection({ type: "view", catalog: catalogName, namespace: namespaceName, view });
    setDetailLoading(false);
    setCatalogInfo(null);
    setCatalogStorage(null);
    setNamespaceInfo(null);
    setTableInfo(null);

    logWorkload("catalog", "view_selected", { view: `${catalogName}.${namespaceName}.${view}` });

    // Get view from cache
    const key = `${catalogName}.${namespaceName}.${view}`;
    const viewData = viewCache[key];
    setSelectedView(viewData || null);
  }

  function toggleCatalog(catalogName: string, e: React.MouseEvent) {
    e.stopPropagation();
    const newExpanded = new Set(expandedCatalogs);
    if (newExpanded.has(catalogName)) {
      newExpanded.delete(catalogName);
    } else {
      newExpanded.add(catalogName);
    }
    setExpandedCatalogs(newExpanded);
  }

  function toggleNamespace(key: string, e: React.MouseEvent) {
    e.stopPropagation();
    const newExpanded = new Set(expandedNamespaces);
    if (newExpanded.has(key)) {
      newExpanded.delete(key);
    } else {
      newExpanded.add(key);
    }
    setExpandedNamespaces(newExpanded);
  }

  function getSelectionKey(): string {
    if (selection.type === "catalog") return `catalog:${selection.catalog}`;
    if (selection.type === "namespace") return `namespace:${selection.catalog}.${selection.namespace}`;
    if (selection.type === "table") return `table:${selection.catalog}.${selection.namespace}.${selection.table}`;
    if (selection.type === "view") return `view:${selection.catalog}.${selection.namespace}.${selection.view}`;
    return "";
  }

  function isSelected(type: string, ...parts: string[]): boolean {
    const key = `${type}:${parts.join(".")}`;
    return getSelectionKey() === key;
  }

  // Get views for the currently selected namespace from the tree
  function getNamespaceViews(catalogName: string, namespaceName: string): ViewSummary[] {
    const nsData = tree[catalogName]?.namespaces[namespaceName];
    if (!nsData?.views) return [];
    return nsData.views
      .map((name) => viewCache[`${catalogName}.${namespaceName}.${name}`])
      .filter(Boolean);
  }

  // Filter tree based on search query
  const filteredTree = useMemo(() => {
    if (!searchQuery.trim()) return tree;

    const query = searchQuery.toLowerCase();
    const filtered: CatalogTree = {};

    for (const [catalog, catalogData] of Object.entries(tree)) {
      const filteredNamespaces: CatalogTree[string]["namespaces"] = {};

      for (const [namespace, nsData] of Object.entries(catalogData.namespaces)) {
        const filteredTables = nsData.tables.filter(
          (table) =>
            table.toLowerCase().includes(query) ||
            namespace.toLowerCase().includes(query) ||
            catalog.toLowerCase().includes(query)
        );

        const filteredViews = (nsData.views || []).filter(
          (view) =>
            view.toLowerCase().includes(query) ||
            namespace.toLowerCase().includes(query) ||
            catalog.toLowerCase().includes(query)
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
        filtered[catalog] = { namespaces: filteredNamespaces };
      }
    }

    return filtered;
  }, [tree, searchQuery]);

  // Auto-expand all nodes when search is active
  useEffect(() => {
    if (searchQuery.trim()) {
      const newExpandedCatalogs = new Set<string>();
      const newExpandedNamespaces = new Set<string>();

      for (const catalog of Object.keys(filteredTree)) {
        newExpandedCatalogs.add(catalog);
        for (const namespace of Object.keys(filteredTree[catalog].namespaces)) {
          newExpandedNamespaces.add(`${catalog}.${namespace}`);
        }
      }

      setExpandedCatalogs(newExpandedCatalogs);
      setExpandedNamespaces(newExpandedNamespaces);
    }
  }, [filteredTree, searchQuery]);

  return (
    <div className="flex gap-6 h-full">
      {/* Catalog Tree */}
      <Card className="w-64 lg:w-80 flex-shrink-0 flex flex-col">
        <CardHeader className="flex-shrink-0">
          <CardTitle className="flex items-center gap-2">
            <Database className="h-5 w-5" />
            Neutron
          </CardTitle>
          <CardDescription>Browse catalogs, namespaces, and tables</CardDescription>
        </CardHeader>
        <CardContent className="flex-1 overflow-hidden flex flex-col gap-2">
          {/* Search input */}
          <div className="relative flex-shrink-0">
            <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
            <Input
              placeholder="Search Neutron..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="pl-8 h-9 text-sm"
            />
            {searchQuery && (
              <button
                onClick={() => setSearchQuery("")}
                className="absolute right-2 top-2.5 text-muted-foreground hover:text-foreground"
                aria-label="Clear search"
              >
                <X className="h-4 w-4" />
              </button>
            )}
          </div>
          <ScrollArea className="flex-1 min-h-0">
            {loading ? (
              <TreeSkeleton />
            ) : Object.keys(filteredTree).length === 0 ? (
              <div className="text-center py-8 text-muted-foreground text-sm">
                {searchQuery ? "No results match your search" : "No tables found. Use the Ingestion tab to add data."}
              </div>
            ) : (
              <div className="space-y-1">
                {Object.entries(filteredTree).map(([catalogName, data]) => (
                  <div key={catalogName}>
                    <button
                      onClick={() => selectCatalog(catalogName)}
                      className={`flex items-center gap-2 w-full px-2 py-1.5 rounded text-left ${
                        isSelected("catalog", catalogName)
                          ? "bg-primary text-primary-foreground"
                          : "hover:bg-accent"
                      }`}
                    >
                      <span
                        onClick={(e) => toggleCatalog(catalogName, e)}
                        className="hover:bg-accent/50 rounded p-0.5"
                      >
                        {expandedCatalogs.has(catalogName) ? (
                          <ChevronDown className="h-4 w-4" />
                        ) : (
                          <ChevronRight className="h-4 w-4" />
                        )}
                      </span>
                      <Folder className="h-4 w-4 text-blue-500" />
                      <span className="font-medium">{catalogName}</span>
                    </button>

                    {expandedCatalogs.has(catalogName) && (
                      <div className="ml-4">
                        {Object.entries(data.namespaces).map(([namespaceName, nsData]) => {
                          const nsKey = `${catalogName}.${namespaceName}`;
                          const qualityColor = getQualityColor(nsData.quality);
                          return (
                            <div key={nsKey}>
                              <button
                                onClick={() => selectNamespace(catalogName, namespaceName)}
                                className={`flex items-center gap-2 w-full px-2 py-1.5 rounded text-left ${
                                  isSelected("namespace", catalogName, namespaceName)
                                    ? "bg-primary text-primary-foreground"
                                    : "hover:bg-accent"
                                }`}
                              >
                                <span
                                  onClick={(e) => toggleNamespace(nsKey, e)}
                                  className="hover:bg-accent/50 rounded p-0.5"
                                >
                                  {expandedNamespaces.has(nsKey) ? (
                                    <ChevronDown className="h-4 w-4" />
                                  ) : (
                                    <ChevronRight className="h-4 w-4" />
                                  )}
                                </span>
                                <Database className={`h-4 w-4 ${qualityColor}`} />
                                <span>{namespaceName}</span>
                              </button>

                              {expandedNamespaces.has(nsKey) && (
                                <div className="ml-8 space-y-0.5">
                                  {nsData.tables.map((table) => (
                                    <button
                                      key={`${nsKey}.${table}`}
                                      onClick={() => selectTable(catalogName, namespaceName, table)}
                                      className={`flex items-center gap-2 w-full px-2 py-1 rounded text-left text-sm ${
                                        isSelected("table", catalogName, namespaceName, table)
                                          ? "bg-primary text-primary-foreground"
                                          : "hover:bg-accent"
                                      }`}
                                    >
                                      <Table2 className="h-3.5 w-3.5 shrink-0" />
                                      <span className="truncate">{table}</span>
                                      {featureBadges.has(`${nsKey}.${table}`) && (
                                        <Badge
                                          variant="secondary"
                                          className="ml-auto text-[9px] px-1 py-0 shrink-0"
                                          title={`Feature view: ${featureBadges.get(`${nsKey}.${table}`)!.view_name} (entity: ${featureBadges.get(`${nsKey}.${table}`)!.entity_name})`}
                                        >
                                          FV
                                        </Badge>
                                      )}
                                    </button>
                                  ))}
                                  {nsData.views?.map((view) => (
                                    <button
                                      key={`${nsKey}.view.${view}`}
                                      onClick={() => selectView(catalogName, namespaceName, view)}
                                      className={`flex items-center gap-2 w-full px-2 py-1 rounded text-left text-sm ${
                                        isSelected("view", catalogName, namespaceName, view)
                                          ? "bg-primary text-primary-foreground"
                                          : "hover:bg-accent"
                                      }`}
                                    >
                                      <Eye className={`h-3.5 w-3.5 ${
                                        isSelected("view", catalogName, namespaceName, view)
                                          ? "text-primary-foreground"
                                          : "text-purple-500"
                                      }`} />
                                      <span>{view}</span>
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
                ))}
              </div>
            )}
          </ScrollArea>
        </CardContent>
      </Card>

      {/* Details Panel */}
      <Card className="flex-1 flex flex-col">
        <CardHeader className="flex-shrink-0">
          <div className="flex items-center justify-between">
            <CardTitle className="flex items-center gap-2">
              {selection.type === "catalog" && <Folder className="h-5 w-5 text-blue-500" />}
              {selection.type === "namespace" && <Database className="h-5 w-5 text-yellow-500" />}
              {selection.type === "table" && <Table2 className="h-5 w-5" />}
              {selection.type === "view" && <Eye className="h-5 w-5 text-purple-500" />}
              {selection.type === "none" && <Layers className="h-5 w-5" />}
              {selection.type === "catalog" && selection.catalog}
              {selection.type === "namespace" && `${selection.catalog}.${selection.namespace}`}
              {selection.type === "table" && `${selection.catalog}.${selection.namespace}.${selection.table}`}
              {selection.type === "view" && `${selection.catalog}.${selection.namespace}.${selection.view}`}
              {selection.type === "none" && "Select an item"}
            </CardTitle>
            {arrowExportEnabled && (selection.type === "table" || selection.type === "view") && (
              <ArrowExportButton
                type={selection.type}
                identifier={`${selection.catalog}.${selection.namespace}.${selection[selection.type]}`}
              />
            )}
          </div>
          <CardDescription>
            {selection.type === "catalog" && "Neutron catalog overview and namespaces"}
            {selection.type === "namespace" && "Namespace tables and views"}
            {selection.type === "table" && "Iceberg table metadata"}
            {selection.type === "view" && "Saved SQL view"}
            {selection.type === "none" && "Select an item from the Neutron catalog tree"}
          </CardDescription>
        </CardHeader>
        <CardContent className="flex-1 overflow-auto">
          {detailLoading ? (
            <DetailPanelSkeleton />
          ) : selection.type === "none" ? (
            <div className="text-center py-12 text-muted-foreground">
              Select a catalog, namespace, or table from the Neutron tree to view its metadata.
            </div>
          ) : selection.type === "catalog" && catalogInfo ? (
            <CatalogPanel
              info={catalogInfo}
              tree={tree}
              storage={catalogStorage}
              storageLoading={storageLoading}
              policies={policies}
              canReadPolicies={canReadPolicies}
              canWritePolicies={canWritePolicies}
            />
          ) : selection.type === "namespace" && namespaceInfo ? (
            <NamespacePanel
              info={namespaceInfo}
              views={getNamespaceViews(selection.catalog!, selection.namespace!)}
              catalogName={selection.catalog!}
              featureBadges={featureBadges}
              policies={policies}
              canReadPolicies={canReadPolicies}
              canWritePolicies={canWritePolicies}
            />
          ) : selection.type === "table" && tableInfo ? (
            <TablePanel
              info={tableInfo}
              tablePath={`${selection.catalog}.${selection.namespace}.${selection.table}`}
              partitionSpec={partitionSpec}
              onRefresh={() => selectTable(selection.catalog!, selection.namespace!, selection.table!)}
              onQueryTable={onNavigateToQuery ? (tablePath: string) => {
                onNavigateToQuery(`SELECT *\nFROM ${tablePath}\nLIMIT 1000`);
              } : undefined}
              onFeaturesChanged={refreshFeatureBadges}
              policies={policies}
              canReadPolicies={canReadPolicies}
              canWritePolicies={canWritePolicies}
            />
          ) : selection.type === "view" && selectedView ? (
            <ViewPanel
              view={selectedView}
              viewPath={`${selection.catalog}.${selection.namespace}.${selection.view}`}
              policies={policies}
              canReadPolicies={canReadPolicies}
              canWritePolicies={canWritePolicies}
            />
          ) : (
            <div className="text-center py-12 text-muted-foreground">
              Failed to load metadata.
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

function CatalogPanel({
  info,
  tree,
  storage,
  storageLoading,
  policies,
  canReadPolicies,
  canWritePolicies,
}: {
  info: CatalogInfo;
  tree: CatalogTree;
  storage: CatalogStorageInfo | null;
  storageLoading: boolean;
  policies: DataPolicy[];
  canReadPolicies: boolean;
  canWritePolicies: boolean;
}) {
  // Count total views across all namespaces in this catalog
  const viewCount = Object.values(tree[info.catalog]?.namespaces ?? {})
    .reduce((sum, ns) => sum + (ns.views?.length ?? 0), 0);

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-4 gap-4">
        <Card>
          <CardContent className="pt-6">
            <div className="text-2xl font-bold">{info.namespace_count}</div>
            <div className="text-sm text-muted-foreground">Namespaces</div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="pt-6">
            <div className="text-2xl font-bold">{info.table_count}</div>
            <div className="text-sm text-muted-foreground">Tables</div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="pt-6">
            <div className="text-2xl font-bold">{viewCount}</div>
            <div className="text-sm text-muted-foreground">Views</div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="pt-6">
            <div className="flex items-center gap-2">
              <HardDrive className="h-5 w-5 text-muted-foreground" />
              {storageLoading ? (
                <div className="text-lg font-bold text-muted-foreground">...</div>
              ) : storage ? (
                <div className="text-lg font-bold">{storage.size.formatted}</div>
              ) : (
                <div className="text-lg font-bold text-muted-foreground">-</div>
              )}
            </div>
            <div className="text-sm text-muted-foreground">
              S3 Storage
              {storage && !storageLoading && (
                <span className="ml-1 text-xs">({storage.object_count.toLocaleString()} objects)</span>
              )}
            </div>
          </CardContent>
        </Card>
      </div>

      <div>
        <h4 className="font-medium mb-3">Namespaces</h4>
        <div className="border rounded-md overflow-hidden">
          <table className="w-full text-sm">
            <thead className="bg-muted">
              <tr>
                <th className="px-4 py-2 text-left font-medium">Name</th>
                <th className="px-4 py-2 text-left font-medium">Tables</th>
                <th className="px-4 py-2 text-left font-medium">Views</th>
              </tr>
            </thead>
            <tbody>
              {info.namespaces.map((ns) => {
                const nsViews = tree[info.catalog]?.namespaces[ns.name]?.views?.length ?? 0;
                return (
                  <tr key={ns.name} className="border-t">
                    <td className="px-4 py-2 font-mono">{ns.name}</td>
                    <td className="px-4 py-2">
                      <Badge variant="secondary">{ns.table_count}</Badge>
                    </td>
                    <td className="px-4 py-2">
                      <Badge variant="secondary">{nsViews}</Badge>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      {canReadPolicies && (
        <NodePoliciesSection
          policies={policies}
          catalogName={info.catalog}
          canCreatePolicy={canWritePolicies}
        />
      )}
    </div>
  );
}

function NamespacePanel({
  info,
  views,
  catalogName,
  featureBadges,
  policies,
  canReadPolicies,
  canWritePolicies,
}: {
  info: NamespaceInfo;
  views: ViewSummary[];
  catalogName: string;
  featureBadges: Map<string, FeatureBadge>;
  policies: DataPolicy[];
  canReadPolicies: boolean;
  canWritePolicies: boolean;
}) {
  return (
    <div className="space-y-6">
      <div className="grid grid-cols-4 gap-4">
        <Card>
          <CardContent className="pt-6">
            <div className="text-2xl font-bold">{info.table_count}</div>
            <div className="text-sm text-muted-foreground">Tables</div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="pt-6">
            <div className="text-2xl font-bold">{views.length}</div>
            <div className="text-sm text-muted-foreground">Views</div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="pt-6">
            <div className="text-lg font-bold">
              <Badge>{info.properties.quality || "N/A"}</Badge>
            </div>
            <div className="text-sm text-muted-foreground">Quality Tier</div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="pt-6">
            <div className="text-lg font-bold truncate">{info.namespace}</div>
            <div className="text-sm text-muted-foreground">Namespace</div>
          </CardContent>
        </Card>
      </div>

      {Object.keys(info.properties).length > 0 && (
        <div>
          <h4 className="font-medium mb-3">Namespace Properties</h4>
          <div className="space-y-2 text-sm">
            {Object.entries(info.properties)
              .filter(([key]) => !key.startsWith("er_diagram"))
              .map(([key, value]) => (
              <div key={key} className="flex gap-2">
                <span className="text-muted-foreground w-32">{key}:</span>
                <span className="font-mono">{value || "(empty)"}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      <div>
        <h4 className="font-medium mb-3">Tables</h4>
        <div className="border rounded-md overflow-hidden">
          <table className="w-full text-sm">
            <thead className="bg-muted">
              <tr>
                <th className="px-4 py-2 text-left font-medium">Name</th>
                <th className="px-4 py-2 text-left font-medium">Last Updated</th>
                <th className="px-4 py-2 text-left font-medium">Snapshot</th>
                <th className="px-4 py-2 text-left font-medium">Features</th>
              </tr>
            </thead>
            <tbody>
              {info.tables.map((table) => {
                const badge = featureBadges.get(
                  `${catalogName}.${info.namespace_name}.${table.name}`
                );
                return (
                  <tr key={table.name} className="border-t">
                    <td className="px-4 py-2 font-mono">{table.name}</td>
                    <td className="px-4 py-2 text-xs">
                      {table.error ? (
                        <Badge variant="destructive">Error</Badge>
                      ) : (
                        formatTimestamp(table.last_updated_ms)
                      )}
                    </td>
                    <td className="px-4 py-2 font-mono text-xs">
                      {table.current_snapshot_id ? `#${table.current_snapshot_id}` : "N/A"}
                    </td>
                    <td className="px-4 py-2">
                      {badge ? (
                        <span className="flex items-center gap-1.5">
                          <Badge variant="secondary" className="text-[10px] px-1 py-0" title={`Feature view: ${badge.view_name}`}>
                            FV
                          </Badge>
                          <Badge variant="outline" className="text-[10px] gap-1">
                            <KeyRound className="h-3 w-3" />
                            {badge.entity_name}
                          </Badge>
                        </span>
                      ) : (
                        <span className="text-xs text-muted-foreground">—</span>
                      )}
                    </td>
                  </tr>
                );
              })}
              {info.tables.length === 0 && (
                <tr>
                  <td colSpan={4} className="px-4 py-4 text-center text-muted-foreground">
                    No tables in this namespace
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {views.length > 0 && (
        <div>
          <h4 className="font-medium mb-3 flex items-center gap-2">
            <Eye className="h-4 w-4 text-purple-500" />
            Views
          </h4>
          <div className="border rounded-md overflow-hidden">
            <table className="w-full text-sm">
              <thead className="bg-muted">
                <tr>
                  <th className="px-4 py-2 text-left font-medium">Name</th>
                  <th className="px-4 py-2 text-left font-medium">Visibility</th>
                  <th className="px-4 py-2 text-left font-medium">Version</th>
                  <th className="px-4 py-2 text-left font-medium">Updated</th>
                </tr>
              </thead>
              <tbody>
                {views.map((view) => (
                  <tr key={view.id} className="border-t">
                    <td className="px-4 py-2 font-mono">{view.name}</td>
                    <td className="px-4 py-2">
                      <Badge variant={
                        view.visibility === "public" ? "default" :
                        view.visibility === "group" ? "secondary" : "outline"
                      }>
                        {view.visibility}
                      </Badge>
                    </td>
                    <td className="px-4 py-2 font-mono text-xs">v{view.version}</td>
                    <td className="px-4 py-2 text-xs">
                      {new Date(view.updated_at).toLocaleString()}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {canReadPolicies && (
        <NodePoliciesSection
          policies={policies}
          catalogName={catalogName}
          namespaceName={info.namespace}
          canCreatePolicy={canWritePolicies}
        />
      )}

      <ErdSection
        catalogName={catalogName}
        namespaceName={info.namespace_name}
        tables={info.tables.map((t) => t.name)}
        views={views.map((v) => v.name)}
        properties={info.properties}
      />
    </div>
  );
}

interface TablePanelProps {
  info: FullTableInfo;
  tablePath: string;
  partitionSpec: PartitionSpec | null;
  onRefresh?: () => void;
  onQueryTable?: (tablePath: string) => void;
  onFeaturesChanged?: () => void;
  policies: DataPolicy[];
  canReadPolicies: boolean;
  canWritePolicies: boolean;
}

function TablePanel({ info, tablePath, partitionSpec, onRefresh, onQueryTable, onFeaturesChanged, policies, canReadPolicies, canWritePolicies }: TablePanelProps) {
  const [copied, setCopied] = useState(false);
  const [activeTab, setActiveTab] = useState("schema");

  // Schema evolution dialog states
  const [addColumnOpen, setAddColumnOpen] = useState(false);
  const [editColumnOpen, setEditColumnOpen] = useState(false);
  const [dropColumnOpen, setDropColumnOpen] = useState(false);
  const [schemaHistoryOpen, setSchemaHistoryOpen] = useState(false);
  const [selectedColumn, setSelectedColumn] = useState<ColumnDefinition | null>(null);

  // Row operations dialog states
  const [deleteRowsOpen, setDeleteRowsOpen] = useState(false);
  const [updateRowsOpen, setUpdateRowsOpen] = useState(false);
  const [rollbackOpen, setRollbackOpen] = useState(false);
  const [timeTravelOpen, setTimeTravelOpen] = useState(false);

  // Local schema state for optimistic updates
  const [schema, setSchema] = useState<ColumnDefinition[]>(info.schema);

  // Update local schema and reset tab when info changes
  useEffect(() => {
    setSchema(info.schema);
    setActiveTab("schema");
  }, [info.schema]);

  // Parse table path for API calls: catalog.namespace.table
  const pathParts = tablePath.split(".");
  const catalogName = pathParts[0];
  const namespaceName = pathParts.slice(1, -1).join(".");
  const namespace = pathParts.slice(0, -1).join(".");
  const tableName = pathParts[pathParts.length - 1];

  const snapshotStats = useMemo(() => {
    const currentSnapshot = info.snapshots.find(
      (s) => s.snapshot_id === info.current_snapshot_id
    );
    const summary = currentSnapshot?.summary ?? {};
    return {
      totalRecords: summary["total-records"] ?? null,
      totalFilesSize: summary["total-files-size"] ?? null,
      totalDataFiles: summary["total-data-files"] ?? null,
    };
  }, [info.snapshots, info.current_snapshot_id]);

  const handleCopyPath = useCallback(() => {
    try {
      if (navigator.clipboard?.writeText) {
        navigator.clipboard.writeText(tablePath);
      } else {
        const textArea = document.createElement("textarea");
        textArea.value = tablePath;
        textArea.style.position = "fixed";
        textArea.style.left = "-9999px";
        document.body.appendChild(textArea);
        textArea.select();
        document.execCommand("copy");
        document.body.removeChild(textArea);
      }
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      // Silent fail
    }
  }, [tablePath]);

  function handleEditColumn(column: ColumnDefinition) {
    setSelectedColumn(column);
    setEditColumnOpen(true);
  }

  function handleDropColumn(column: ColumnDefinition) {
    setSelectedColumn(column);
    setDropColumnOpen(true);
  }

  function handleSchemaUpdate(newSchema: ColumnDefinition[]) {
    setSchema(newSchema);
    onRefresh?.();
  }

  function handleRowOperationSuccess() {
    onRefresh?.();
  }

  return (
    <>
      <Tabs value={activeTab} onValueChange={setActiveTab} className="space-y-4">
        <TabsList>
          <TabsTrigger value="schema" className="flex items-center gap-2">
            <FileText className="h-4 w-4" />
            Schema
          </TabsTrigger>
          <TabsTrigger value="preview" className="flex items-center gap-2">
            <Rows3 className="h-4 w-4" />
            Preview
          </TabsTrigger>
          <TabsTrigger value="metadata" className="flex items-center gap-2">
            <Database className="h-4 w-4" />
            Metadata
          </TabsTrigger>
          <TabsTrigger value="snapshots" className="flex items-center gap-2">
            <Clock className="h-4 w-4" />
            Snapshots ({info.snapshot_count})
          </TabsTrigger>
          <TabsTrigger value="features" className="flex items-center gap-2">
            <Boxes className="h-4 w-4" />
            Features
          </TabsTrigger>
        </TabsList>

        <TabsContent value="schema">
          <div className="mb-4">
            <h4 className="text-sm font-medium text-muted-foreground mb-2">Table Path</h4>
            <div className="flex items-center gap-2">
              <button
                onClick={handleCopyPath}
                className="p-2 hover:bg-accent rounded-md transition-colors"
                title={copied ? "Copied!" : "Copy to clipboard"}
              >
                {copied ? (
                  <Check className="h-4 w-4 text-green-500" />
                ) : (
                  <Copy className="h-4 w-4 text-muted-foreground" />
                )}
              </button>
              <code className="flex-1 px-3 py-2 bg-muted rounded-md font-mono text-sm">
                {tablePath}
              </code>
            </div>
          </div>

          {/* Schema Evolution Toolbar */}
          <div className="flex items-center gap-2 mb-4">
            <TooltipProvider>
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setAddColumnOpen(true)}
                  >
                    <Plus className="h-4 w-4 mr-1" />
                    Add Column
                  </Button>
                </TooltipTrigger>
                <TooltipContent>Add a new column to the table</TooltipContent>
              </Tooltip>
            </TooltipProvider>

            <TooltipProvider>
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setSchemaHistoryOpen(true)}
                  >
                    <History className="h-4 w-4 mr-1" />
                    History
                  </Button>
                </TooltipTrigger>
                <TooltipContent>View schema version history</TooltipContent>
              </Tooltip>
            </TooltipProvider>

            <div className="flex-1" />

            <TooltipProvider>
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setUpdateRowsOpen(true)}
                  >
                    <Edit className="h-4 w-4 mr-1" />
                    Update Rows
                  </Button>
                </TooltipTrigger>
                <TooltipContent>Update column values for matching rows</TooltipContent>
              </Tooltip>
            </TooltipProvider>

            <TooltipProvider>
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setDeleteRowsOpen(true)}
                  >
                    <Trash2 className="h-4 w-4 mr-1" />
                    Delete Rows
                  </Button>
                </TooltipTrigger>
                <TooltipContent>Delete rows matching a filter</TooltipContent>
              </Tooltip>
            </TooltipProvider>
          </div>

          <div className="border rounded-md overflow-hidden">
            <table className="w-full text-sm">
              <thead className="bg-muted">
                <tr>
                  <th className="px-4 py-2 text-left font-medium">ID</th>
                  <th className="px-4 py-2 text-left font-medium">Column</th>
                  <th className="px-4 py-2 text-left font-medium">Type</th>
                  <th className="px-4 py-2 text-left font-medium">Nullable</th>
                  <th className="px-4 py-2 text-right font-medium">Actions</th>
                </tr>
              </thead>
              <tbody>
                {schema.map((field) => (
                  <tr key={field.field_id} className="border-t group hover:bg-accent/30">
                    <td className="px-4 py-2 text-muted-foreground">{field.field_id}</td>
                    <td className="px-4 py-2 font-mono">{field.name}</td>
                    <td className="px-4 py-2">
                      <Badge variant="secondary">{field.type}</Badge>
                    </td>
                    <td className="px-4 py-2">
                      {field.nullable ? (
                        <Badge variant="outline">Yes</Badge>
                      ) : (
                        <Badge variant="default">No</Badge>
                      )}
                    </td>
                    <td className="px-4 py-2 text-right">
                      <div className="flex items-center justify-end gap-1 opacity-0 group-hover:opacity-100 transition-opacity">
                        <TooltipProvider>
                          <Tooltip>
                            <TooltipTrigger asChild>
                              <Button
                                variant="ghost"
                                size="icon"
                                className="h-7 w-7"
                                onClick={() => handleEditColumn(field)}
                                aria-label="Edit column"
                              >
                                <Edit className="h-3.5 w-3.5" />
                              </Button>
                            </TooltipTrigger>
                            <TooltipContent>Edit column</TooltipContent>
                          </Tooltip>
                        </TooltipProvider>
                        <TooltipProvider>
                          <Tooltip>
                            <TooltipTrigger asChild>
                              <Button
                                variant="ghost"
                                size="icon"
                                className="h-7 w-7 text-destructive hover:text-destructive"
                                onClick={() => handleDropColumn(field)}
                                aria-label="Drop column"
                              >
                                <Trash2 className="h-3.5 w-3.5" />
                              </Button>
                            </TooltipTrigger>
                            <TooltipContent>Drop column</TooltipContent>
                          </Tooltip>
                        </TooltipProvider>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </TabsContent>

      <TabsContent value="preview">
        <DataPreviewTab
          tablePath={tablePath}
          schema={schema}
          snapshotStats={snapshotStats}
          isActive={activeTab === "preview"}
          onQueryTable={onQueryTable}
        />
      </TabsContent>

      <TabsContent value="features">
        <TableFeaturesTab
          tablePath={tablePath}
          columns={schema.map((s) => ({ name: s.name, type: s.type }))}
          isActive={activeTab === "features"}
          onFeaturesChanged={onFeaturesChanged}
        />
      </TabsContent>

      <TabsContent value="metadata">
        <div className="space-y-6">
          <div className="grid grid-cols-2 gap-4">
            <Card>
              <CardContent className="pt-6">
                <div className="text-sm font-mono truncate">{info.current_snapshot_id || "N/A"}</div>
                <div className="text-sm text-muted-foreground">Current Snapshot</div>
              </CardContent>
            </Card>
            <Card>
              <CardContent className="pt-6">
                <div className="text-sm">{formatTimestamp(info.last_updated_ms)}</div>
                <div className="text-sm text-muted-foreground">Last Updated</div>
              </CardContent>
            </Card>
          </div>

          <div>
            <h4 className="font-medium mb-3">Location</h4>
            <div className="p-3 bg-muted rounded-md font-mono text-xs break-all">
              {info.location}
            </div>
          </div>

          <div>
            <h4 className="font-medium mb-3">Partitioning</h4>
            {partitionSpec?.is_partitioned ? (
              <div className="border rounded-md overflow-hidden">
                <table className="w-full text-sm">
                  <thead className="bg-muted">
                    <tr>
                      <th className="px-4 py-2 text-left font-medium">Source Column</th>
                      <th className="px-4 py-2 text-left font-medium">Transform</th>
                      <th className="px-4 py-2 text-left font-medium">Arg</th>
                      <th className="px-4 py-2 text-left font-medium">Name</th>
                    </tr>
                  </thead>
                  <tbody>
                    {partitionSpec.partition_spec.map((field, idx) => (
                      <tr key={idx} className="border-t">
                        <td className="px-4 py-2 font-mono">{field.source_column}</td>
                        <td className="px-4 py-2">
                          <Badge variant="secondary">{field.transform}</Badge>
                        </td>
                        <td className="px-4 py-2 font-mono">
                          {field.transform_arg ?? "—"}
                        </td>
                        <td className="px-4 py-2 font-mono text-muted-foreground">
                          {field.name}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <Badge variant="outline">Not Partitioned</Badge>
            )}
          </div>

          <div>
            <h4 className="font-medium mb-3">Properties</h4>
            <div className="space-y-2 text-sm">
              {Object.entries(info.properties).length > 0 ? (
                Object.entries(info.properties).map(([key, value]) => (
                  <div key={key} className="flex gap-2">
                    <span className="text-muted-foreground min-w-32">{key}:</span>
                    <span className="font-mono break-all">{value}</span>
                  </div>
                ))
              ) : (
                <div className="text-muted-foreground">No properties</div>
              )}
            </div>
          </div>
        </div>
      </TabsContent>

      <TabsContent value="snapshots">
        {/* Time Travel and Rollback Buttons */}
        <div className="flex justify-end gap-2 mb-4">
          {info.snapshots.length > 0 && (
            <TooltipProvider>
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setTimeTravelOpen(true)}
                  >
                    <History className="h-4 w-4 mr-1" />
                    Time Travel
                  </Button>
                </TooltipTrigger>
                <TooltipContent>View data at a historical snapshot</TooltipContent>
              </Tooltip>
            </TooltipProvider>
          )}
          {info.snapshots.length > 1 && (
            <TooltipProvider>
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setRollbackOpen(true)}
                  >
                    <RotateCcw className="h-4 w-4 mr-1" />
                    Rollback
                  </Button>
                </TooltipTrigger>
                <TooltipContent>Rollback to a previous snapshot</TooltipContent>
              </Tooltip>
            </TooltipProvider>
          )}
        </div>

        <div className="border rounded-md overflow-hidden">
          <table className="w-full text-sm">
            <thead className="bg-muted">
              <tr>
                <th className="px-4 py-2 text-left font-medium">Snapshot ID</th>
                <th className="px-4 py-2 text-left font-medium">Timestamp</th>
                <th className="px-4 py-2 text-left font-medium">Operation</th>
                <th className="px-4 py-2 text-left font-medium">Records</th>
                <th className="px-4 py-2 text-left font-medium">Size</th>
              </tr>
            </thead>
            <tbody>
              {info.snapshots.map((snapshot) => (
                <tr
                  key={snapshot.snapshot_id}
                  className={`border-t ${
                    snapshot.snapshot_id === info.current_snapshot_id ? "bg-primary/5" : ""
                  }`}
                >
                  <td className="px-4 py-2 font-mono text-xs">
                    {snapshot.snapshot_id}
                    {snapshot.snapshot_id === info.current_snapshot_id && (
                      <Badge variant="default" className="ml-2">Current</Badge>
                    )}
                  </td>
                  <td className="px-4 py-2 text-xs">{formatTimestamp(snapshot.timestamp_ms)}</td>
                  <td className="px-4 py-2">
                    <Badge variant="outline">{snapshot.operation || "unknown"}</Badge>
                  </td>
                  <td className="px-4 py-2 font-mono text-xs">
                    {snapshot.summary["total-records"] || "N/A"}
                  </td>
                  <td className="px-4 py-2 font-mono text-xs">
                    {formatBytes(snapshot.summary["total-files-size"])}
                  </td>
                </tr>
              ))}
              {info.snapshots.length === 0 && (
                <tr>
                  <td colSpan={5} className="px-4 py-8 text-center text-muted-foreground">
                    No snapshots available
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </TabsContent>
    </Tabs>

    {/* Schema Evolution Dialogs */}
    <AddColumnDialog
      open={addColumnOpen}
      onOpenChange={setAddColumnOpen}
      namespace={namespace}
      tableName={tableName}
      existingColumns={schema}
      onSuccess={handleSchemaUpdate}
    />

    <EditColumnDialog
      open={editColumnOpen}
      onOpenChange={setEditColumnOpen}
      namespace={namespace}
      tableName={tableName}
      column={selectedColumn}
      existingColumns={schema}
      onSuccess={handleSchemaUpdate}
    />

    <DropColumnDialog
      open={dropColumnOpen}
      onOpenChange={setDropColumnOpen}
      namespace={namespace}
      tableName={tableName}
      column={selectedColumn}
      onSuccess={handleSchemaUpdate}
    />

    <SchemaHistoryDialog
      open={schemaHistoryOpen}
      onOpenChange={setSchemaHistoryOpen}
      namespace={namespace}
      tableName={tableName}
    />

    {/* Row Operations Dialogs */}
    <DeleteRowsDialog
      open={deleteRowsOpen}
      onOpenChange={setDeleteRowsOpen}
      namespace={namespace}
      tableName={tableName}
      columns={schema}
      onSuccess={handleRowOperationSuccess}
    />

    <UpdateRowsDialog
      open={updateRowsOpen}
      onOpenChange={setUpdateRowsOpen}
      namespace={namespace}
      tableName={tableName}
      columns={schema}
      onSuccess={handleRowOperationSuccess}
    />

    <RollbackDialog
      open={rollbackOpen}
      onOpenChange={setRollbackOpen}
      namespace={namespace}
      tableName={tableName}
      currentSnapshotId={info.current_snapshot_id}
      snapshots={info.snapshots as SnapshotInfo[]}
      onSuccess={handleRowOperationSuccess}
    />

    <TimeTravelViewer
      open={timeTravelOpen}
      onOpenChange={setTimeTravelOpen}
      catalog={catalogName}
      namespace={namespaceName}
      tableName={tableName}
      currentSnapshotId={info.current_snapshot_id}
      snapshots={info.snapshots as SnapshotInfo[]}
    />

    {canReadPolicies && (
      <div className="mt-6">
        <NodePoliciesSection
          policies={policies}
          catalogName={catalogName}
          namespaceName={namespaceName}
          tableName={tableName}
          canCreatePolicy={canWritePolicies}
        />
      </div>
    )}
  </>
  );
}

function ViewPanel({
  view,
  viewPath,
  policies,
  canReadPolicies,
  canWritePolicies,
}: {
  view: ViewSummary;
  viewPath: string;
  policies: DataPolicy[];
  canReadPolicies: boolean;
  canWritePolicies: boolean;
}) {
  const [copied, setCopied] = useState(false);

  const handleCopyPath = useCallback(() => {
    try {
      if (navigator.clipboard?.writeText) {
        navigator.clipboard.writeText(viewPath);
      } else {
        const textArea = document.createElement("textarea");
        textArea.value = viewPath;
        textArea.style.position = "fixed";
        textArea.style.left = "-9999px";
        document.body.appendChild(textArea);
        textArea.select();
        document.execCommand("copy");
        document.body.removeChild(textArea);
      }
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      // Silent fail for clipboard - button state already provides feedback
    }
  }, [viewPath]);

  const viewPathParts = useMemo(() => {
    const parts = viewPath.split(".");
    return {
      catalogName: parts[0],
      namespaceName: parts.slice(1, -1).join("."),
      viewName: parts[parts.length - 1],
    };
  }, [viewPath]);

  return (
    <div className="space-y-6">
      {/* View Path */}
      <div>
        <h4 className="text-sm font-medium text-muted-foreground mb-2">View Path</h4>
        <div className="flex items-center gap-2">
          <button
            onClick={handleCopyPath}
            className="p-2 hover:bg-accent rounded-md transition-colors"
            title={copied ? "Copied!" : "Copy to clipboard"}
          >
            {copied ? (
              <Check className="h-4 w-4 text-green-500" />
            ) : (
              <Copy className="h-4 w-4 text-muted-foreground" />
            )}
          </button>
          <code className="flex-1 px-3 py-2 bg-muted rounded-md font-mono text-sm">
            {viewPath}
          </code>
        </div>
      </div>

      {/* View Details */}
      <div className="grid grid-cols-2 gap-4">
        <Card>
          <CardContent className="pt-6">
            <div className="text-2xl font-bold">{view.version}</div>
            <div className="text-sm text-muted-foreground">Version</div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="pt-6">
            <div className="text-lg font-bold">
              <Badge variant={view.visibility === "public" ? "default" : view.visibility === "group" ? "secondary" : "outline"}>
                {view.visibility}
              </Badge>
            </div>
            <div className="text-sm text-muted-foreground">Visibility</div>
          </CardContent>
        </Card>
      </div>

      {/* Description */}
      {view.description && (
        <div>
          <h4 className="font-medium mb-2">Description</h4>
          <p className="text-sm text-muted-foreground">{view.description}</p>
        </div>
      )}

      {/* Tags */}
      {view.tags && view.tags.length > 0 && (
        <div>
          <h4 className="font-medium mb-2">Tags</h4>
          <div className="flex flex-wrap gap-2">
            {view.tags.map((tag) => (
              <Badge key={tag.id} variant="outline">
                {tag.name}
              </Badge>
            ))}
          </div>
        </div>
      )}

      {/* Metadata */}
      <div>
        <h4 className="font-medium mb-3">Metadata</h4>
        <div className="space-y-2 text-sm">
          <div className="flex gap-2">
            <span className="text-muted-foreground w-32">Owner:</span>
            <span>{view.owner_name || view.owner_id}</span>
          </div>
          <div className="flex gap-2">
            <span className="text-muted-foreground w-32">Stars:</span>
            <span>{view.star_count}</span>
          </div>
          <div className="flex gap-2">
            <span className="text-muted-foreground w-32">Executions:</span>
            <span>{view.execution_count}</span>
          </div>
          <div className="flex gap-2">
            <span className="text-muted-foreground w-32">Created:</span>
            <span>{new Date(view.created_at).toLocaleString()}</span>
          </div>
          <div className="flex gap-2">
            <span className="text-muted-foreground w-32">Updated:</span>
            <span>{new Date(view.updated_at).toLocaleString()}</span>
          </div>
        </div>
      </div>

      {canReadPolicies && (
        <NodePoliciesSection
          policies={policies}
          catalogName={viewPathParts.catalogName}
          namespaceName={viewPathParts.namespaceName}
          tableName={viewPathParts.viewName}
          canCreatePolicy={canWritePolicies}
        />
      )}
    </div>
  );
}
