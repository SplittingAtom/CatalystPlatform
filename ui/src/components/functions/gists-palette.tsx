"use client";

import { useState, useEffect, useCallback, useMemo } from "react";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import {
  ChevronRight,
  ChevronDown,
  Database,
  FileCode,
  Folder,
  Table2,
  Search,
  GripVertical,
  Eye,
} from "lucide-react";
import { useDraggable } from "@dnd-kit/core";
import { listGists } from "@/lib/gists-api";
import { getCatalogTree } from "@/lib/api";
import { listViews } from "@/lib/views-api";
import type { GistSummary } from "@/types/gists";
import { useAuth } from "@/components/auth/auth-provider";

interface GistsPaletteProps {
  onInsertCode: (code: string) => void;
  onInsertTable: (tablePath: string) => void;
}

// Catalog tree type from API
type CatalogTree = Record<
  string,
  {
    namespaces: Record<
      string,
      { tables: string[]; views: string[]; quality?: "sandbox" | "bronze" | "silver" | "gold" }
    >;
  }
>;

// Get database icon color based on quality tier
function getDatabaseIconColor(quality?: string, schemaName?: string): string {
  // Check explicit quality first
  if (quality) {
    switch (quality) {
      case "bronze":
        return "text-amber-600";
      case "silver":
        return "text-slate-400";
      case "gold":
        return "text-yellow-500";
      case "sandbox":
        return "text-purple-500";
      default:
        return "text-yellow-500";
    }
  }
  // Fall back to schema name pattern
  if (schemaName) {
    if (schemaName.includes("bronze")) return "text-amber-600";
    if (schemaName.includes("silver")) return "text-slate-400";
    if (schemaName.includes("gold")) return "text-yellow-500";
    if (schemaName.includes("sandbox")) return "text-purple-500";
  }
  return "text-yellow-500";
}

// Draggable table item
function DraggableTableItem({
  domain,
  database,
  table,
  onInsert,
}: {
  domain: string;
  database: string;
  table: string;
  onInsert: (tablePath: string) => void;
}) {
  const fullPath = `${domain}.${database}.${table}`;

  const { attributes, listeners, setNodeRef, isDragging } = useDraggable({
    id: `table-${fullPath}`,
    data: {
      type: "table",
      tablePath: fullPath,
      tableName: table,
      domain,
      database,
    },
  });

  return (
    <button
      ref={setNodeRef}
      onClick={() => onInsert(fullPath)}
      className={`flex items-center gap-2 w-full px-2 py-1 rounded text-left text-sm hover:bg-accent ${
        isDragging ? "opacity-50" : ""
      }`}
      {...attributes}
      {...listeners}
    >
      <GripVertical className="h-3 w-3 text-muted-foreground cursor-grab" />
      <Table2 className="h-3.5 w-3.5 flex-shrink-0" />
      <span className="truncate">{table}</span>
    </button>
  );
}

// Draggable view item
function DraggableViewItem({
  domain,
  database,
  view,
  onInsert,
}: {
  domain: string;
  database: string;
  view: string;
  onInsert: (viewPath: string) => void;
}) {
  const fullPath = `${domain}.${database}.${view}`;

  const { attributes, listeners, setNodeRef, isDragging } = useDraggable({
    id: `view-${fullPath}`,
    data: {
      type: "view",
      viewPath: fullPath,
      viewName: view,
      domain,
      database,
    },
  });

  return (
    <button
      ref={setNodeRef}
      onClick={() => onInsert(fullPath)}
      className={`flex items-center gap-2 w-full px-2 py-1 rounded text-left text-sm hover:bg-accent ${
        isDragging ? "opacity-50" : ""
      }`}
      {...attributes}
      {...listeners}
    >
      <GripVertical className="h-3 w-3 text-muted-foreground cursor-grab" />
      <Eye className="h-3.5 w-3.5 flex-shrink-0 text-purple-500" />
      <span className="truncate">{view}</span>
    </button>
  );
}

// Draggable gist item
function DraggableGist({
  gist,
  onInsert,
}: {
  gist: GistSummary;
  onInsert: (code: string) => void;
}) {
  const { attributes, listeners, setNodeRef, isDragging } = useDraggable({
    id: `gist-${gist.id}`,
    data: {
      type: "gist",
      gistId: gist.id,
      gistTitle: gist.title,
    },
  });

  return (
    <div
      ref={setNodeRef}
      {...listeners}
      {...attributes}
      className={`flex items-center gap-2 p-2 rounded-md cursor-grab hover:bg-muted/50 text-sm ${
        isDragging ? "opacity-50" : ""
      }`}
    >
      <GripVertical className="h-3 w-3 text-muted-foreground" />
      <FileCode className="h-4 w-4 text-blue-500 flex-shrink-0" />
      <span className="truncate">{gist.title}</span>
    </div>
  );
}

export function GistsPalette({ onInsertCode, onInsertTable }: GistsPaletteProps) {
  const { user, isLoading: authLoading } = useAuth();

  // Python gists state
  const [gists, setGists] = useState<GistSummary[]>([]);
  const [gistsLoading, setGistsLoading] = useState(true);
  const [gistsSearch, setGistsSearch] = useState("");

  // Catalog tree state
  const [tree, setTree] = useState<CatalogTree>({});
  const [catalogLoading, setCatalogLoading] = useState(true);
  const [catalogSearch, setCatalogSearch] = useState("");

  // Expand state
  const [expandedDomains, setExpandedDomains] = useState<Set<string>>(new Set());
  const [expandedDatabases, setExpandedDatabases] = useState<Set<string>>(new Set());

  // Sections open state
  const [databasesOpen, setDatabasesOpen] = useState(true);
  const [gistsOpen, setGistsOpen] = useState(true);

  // Fetch Python gists
  const fetchGists = useCallback(async () => {
    setGistsLoading(true);
    const result = await listGists({
      scope: "my",
      language: "python",
      search: gistsSearch || undefined,
      limit: 50,
    });
    if (result.data) {
      setGists(result.data.gists);
    }
    setGistsLoading(false);
  }, [gistsSearch]);

  useEffect(() => {
    fetchGists();
  }, [fetchGists]);

  // Fetch catalog tree and views - reload when auth state changes
  useEffect(() => {
    if (authLoading) return;

    const fetchCatalog = async () => {
      setCatalogLoading(true);

      // Load tree and views in parallel
      const [treeResult, viewsResult] = await Promise.all([
        getCatalogTree(),
        listViews({ limit: 1000 })
      ]);

      if (treeResult.data?.tree) {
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

        // Add views to tree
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
          }
        }

        setTree(treeWithViews);

        // Auto-expand first domain if there's only one
        const domains = Object.keys(treeWithViews);
        if (domains.length === 1) {
          setExpandedDomains(new Set([domains[0]]));
          // Auto-expand first namespace too
          const namespaces = Object.keys(treeWithViews[domains[0]].namespaces);
          if (namespaces.length <= 3) {
            setExpandedDatabases(new Set(namespaces.map((ns) => `${domains[0]}.${ns}`)));
          }
        }
      }
      setCatalogLoading(false);
    };
    fetchCatalog();
  }, [user?.id, authLoading]);

  // Filter tree based on search query
  const filteredTree = useMemo(() => {
    if (!catalogSearch.trim()) return tree;

    const query = catalogSearch.toLowerCase();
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
  }, [tree, catalogSearch]);

  // Auto-expand filtered results
  useEffect(() => {
    if (catalogSearch.trim()) {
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
  }, [filteredTree, catalogSearch]);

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

  return (
    <div className="h-full flex flex-col border-l">
      {/* Databases Section */}
      <Collapsible open={databasesOpen} onOpenChange={setDatabasesOpen}>
        <CollapsibleTrigger className="flex items-center gap-2 p-3 w-full hover:bg-muted/50 border-b">
          {databasesOpen ? (
            <ChevronDown className="h-4 w-4" />
          ) : (
            <ChevronRight className="h-4 w-4" />
          )}
          <Database className="h-4 w-4 text-yellow-500" />
          <span className="font-medium text-sm">Tables & Views</span>
        </CollapsibleTrigger>
        <CollapsibleContent className="border-b">
          <div className="p-2">
            <div className="relative mb-2">
              <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
              <Input
                placeholder="Search tables & views..."
                value={catalogSearch}
                onChange={(e) => setCatalogSearch(e.target.value)}
                className="pl-8 h-9 text-sm"
              />
            </div>
            <ScrollArea className="h-[250px]">
              {catalogLoading ? (
                <div className="space-y-2 p-2">
                  <Skeleton className="h-5 w-full" />
                  <Skeleton className="h-5 w-3/4" />
                  <Skeleton className="h-5 w-2/3" />
                </div>
              ) : Object.keys(filteredTree).length === 0 ? (
                <div className="text-center py-8 text-muted-foreground text-sm">
                  {catalogSearch ? "No tables or views match your search" : "No tables or views found"}
                </div>
              ) : (
                <div className="space-y-0.5">
                  {Object.entries(filteredTree)
                    .sort(([a], [b]) => a.localeCompare(b))
                    .map(([domain, domainData]) => (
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
                            {Object.entries(domainData.namespaces)
                              .sort(([a], [b]) => a.localeCompare(b))
                              .map(([namespace, nsData]) => {
                                const nsKey = `${domain}.${namespace}`;
                                const [, schemaName] = namespace.split(".");
                                const quality = nsData.quality;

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
                                      <Database
                                        className={`h-4 w-4 ${getDatabaseIconColor(
                                          quality,
                                          schemaName
                                        )}`}
                                      />
                                      <span className="text-sm">{namespace}</span>
                                    </button>

                                    {/* Tables and Views */}
                                    {expandedDatabases.has(nsKey) && (
                                      <div className="ml-4 space-y-0.5">
                                        {/* Tables */}
                                        {[...nsData.tables]
                                          .sort((a, b) => a.localeCompare(b))
                                          .map((table) => (
                                            <DraggableTableItem
                                              key={`${domain}.${namespace}.${table}`}
                                              domain={domain}
                                              database={namespace}
                                              table={table}
                                              onInsert={onInsertTable}
                                            />
                                          ))}
                                        {/* Views */}
                                        {(nsData.views || [])
                                          .sort((a, b) => a.localeCompare(b))
                                          .map((view) => (
                                            <DraggableViewItem
                                              key={`${domain}.${namespace}.view.${view}`}
                                              domain={domain}
                                              database={namespace}
                                              view={view}
                                              onInsert={onInsertTable}
                                            />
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
          </div>
        </CollapsibleContent>
      </Collapsible>

      {/* Python Gists Section */}
      <Collapsible
        open={gistsOpen}
        onOpenChange={setGistsOpen}
        className="flex-1 flex flex-col min-h-0"
      >
        <CollapsibleTrigger className="flex items-center gap-2 p-3 w-full hover:bg-muted/50 border-b">
          {gistsOpen ? (
            <ChevronDown className="h-4 w-4" />
          ) : (
            <ChevronRight className="h-4 w-4" />
          )}
          <FileCode className="h-4 w-4 text-blue-500" />
          <span className="font-medium text-sm">Python Gists</span>
          {!gistsLoading && (
            <span className="text-xs text-muted-foreground ml-auto">
              {gists.length}
            </span>
          )}
        </CollapsibleTrigger>
        <CollapsibleContent className="flex-1 min-h-0 flex flex-col">
          <div className="p-2 flex-1 min-h-0 flex flex-col">
            <div className="relative mb-2">
              <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
              <Input
                placeholder="Search gists..."
                value={gistsSearch}
                onChange={(e) => setGistsSearch(e.target.value)}
                className="pl-8 h-9 text-sm"
              />
            </div>
            <ScrollArea className="flex-1">
              {gistsLoading ? (
                <div className="space-y-2 p-2">
                  <Skeleton className="h-8 w-full" />
                  <Skeleton className="h-8 w-full" />
                  <Skeleton className="h-8 w-full" />
                </div>
              ) : gists.length === 0 ? (
                <div className="p-4 text-center text-muted-foreground text-xs">
                  No Python gists found
                </div>
              ) : (
                <div className="space-y-1">
                  {gists.map((gist) => (
                    <DraggableGist
                      key={gist.id}
                      gist={gist}
                      onInsert={onInsertCode}
                    />
                  ))}
                </div>
              )}
            </ScrollArea>
          </div>
        </CollapsibleContent>
      </Collapsible>

      {/* Help text */}
      <div className="p-2 border-t text-[10px] text-muted-foreground">
        Click or drag tables/views to insert{" "}
        <code className="bg-muted px-1 rounded">load_table()</code>
      </div>
    </div>
  );
}
