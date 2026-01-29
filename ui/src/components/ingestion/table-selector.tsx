"use client";

import { useState, useEffect } from "react";
import { Database, Table, Eye, ChevronRight, ChevronDown, Loader2 } from "lucide-react";
import { getCatalogTree } from "@/lib/api";
import { listViews } from "@/lib/views-api";
import { cn } from "@/lib/utils";

interface TableSelectorProps {
  value: string;
  onChange: (tableIdentifier: string) => void;
  placeholder?: string;
}

interface CatalogTree {
  [catalog: string]: {
    namespaces: {
      [namespace: string]: {
        tables: string[];
        views: string[];
        quality?: "sandbox" | "bronze" | "silver" | "gold";
      };
    };
  };
}

const MAX_VIEWS = 1000;

export function TableSelector({ value, onChange, placeholder = "Select a table..." }: TableSelectorProps) {
  const [tree, setTree] = useState<CatalogTree | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [expandedDomains, setExpandedDomains] = useState<Set<string>>(new Set());
  const [expandedDatabases, setExpandedDatabases] = useState<Set<string>>(new Set());

  useEffect(() => {
    const fetchTree = async () => {
      setLoading(true);

      const [treeResult, viewsResult] = await Promise.all([
        getCatalogTree(),
        listViews({ limit: MAX_VIEWS }),
      ]);

      setLoading(false);

      if (treeResult.error) {
        setError(treeResult.error);
      } else if (treeResult.data) {
        // Build tree with views arrays
        const treeWithViews: CatalogTree = {};
        for (const [catalog, data] of Object.entries(treeResult.data.tree)) {
          treeWithViews[catalog] = { namespaces: {} };
          for (const [namespace, nsData] of Object.entries(data.namespaces)) {
            treeWithViews[catalog].namespaces[namespace] = {
              ...nsData,
              views: [],
            };
          }
        }

        // Merge views into tree
        if (viewsResult.data?.views) {
          for (const view of viewsResult.data.views) {
            if (!treeWithViews[view.catalog]) {
              treeWithViews[view.catalog] = { namespaces: {} };
            }
            if (!treeWithViews[view.catalog].namespaces[view.namespace]) {
              treeWithViews[view.catalog].namespaces[view.namespace] = {
                tables: [],
                views: [],
              };
            }
            const ns = treeWithViews[view.catalog].namespaces[view.namespace];
            if (!ns.views.includes(view.name)) {
              ns.views.push(view.name);
            }
          }
        }

        setTree(treeWithViews);

        // Auto-expand if there's only one domain
        const domains = Object.keys(treeWithViews);
        if (domains.length === 1) {
          setExpandedDomains(new Set([domains[0]]));
        }
      }
    };
    fetchTree();
  }, []);

  const toggleDomain = (domain: string) => {
    setExpandedDomains((prev) => {
      const next = new Set(prev);
      if (next.has(domain)) {
        next.delete(domain);
      } else {
        next.add(domain);
      }
      return next;
    });
  };

  const toggleDatabase = (key: string) => {
    setExpandedDatabases((prev) => {
      const next = new Set(prev);
      if (next.has(key)) {
        next.delete(key);
      } else {
        next.add(key);
      }
      return next;
    });
  };

  const getQualityColor = (quality?: string) => {
    switch (quality) {
      case "gold":
        return "text-yellow-500";
      case "silver":
        return "text-slate-400";
      case "bronze":
        return "text-amber-600";
      case "sandbox":
        return "text-purple-500";
      default:
        return "text-muted-foreground";
    }
  };

  if (loading) {
    return (
      <div className="border rounded-md p-4 flex items-center justify-center text-muted-foreground">
        <Loader2 className="h-4 w-4 mr-2 animate-spin" />
        Loading catalog...
      </div>
    );
  }

  if (error) {
    return (
      <div className="border rounded-md p-4 text-sm text-red-500">
        Failed to load catalog: {error}
      </div>
    );
  }

  if (!tree || Object.keys(tree).length === 0) {
    return (
      <div className="border rounded-md p-4 text-sm text-muted-foreground">
        No tables or views found in catalog
      </div>
    );
  }

  // Check if selected value is a view
  const isSelectedView = (() => {
    if (!value || !tree) return false;
    const parts = value.split(".");
    if (parts.length !== 3) return false;
    return tree[parts[0]]?.namespaces[parts[1]]?.views?.includes(parts[2]) ?? false;
  })();

  return (
    <div className="border rounded-md max-h-64 overflow-y-auto">
      {value && (
        <div className="px-3 py-2 bg-primary/10 border-b text-sm font-medium flex items-center gap-2">
          {isSelectedView ? (
            <Eye className="h-4 w-4 text-purple-500" />
          ) : (
            <Table className="h-4 w-4" />
          )}
          Selected: <span className="font-mono">{value}</span>
        </div>
      )}
      <div className="p-1">
        {Object.entries(tree).map(([domain, domainData]) => (
          <div key={domain}>
            {/* Domain level */}
            <button
              type="button"
              onClick={() => toggleDomain(domain)}
              className="w-full flex items-center gap-1 px-2 py-1.5 hover:bg-muted rounded text-sm font-medium"
            >
              {expandedDomains.has(domain) ? (
                <ChevronDown className="h-4 w-4" />
              ) : (
                <ChevronRight className="h-4 w-4" />
              )}
              <Database className="h-4 w-4 text-blue-500" />
              {domain}
            </button>

            {/* Namespace level */}
            {expandedDomains.has(domain) && (
              <div className="ml-4">
                {Object.entries(domainData.namespaces).map(([namespace, nsData]) => {
                  const nsKey = `${domain}.${namespace}`;
                  return (
                    <div key={nsKey}>
                      <button
                        type="button"
                        onClick={() => toggleDatabase(nsKey)}
                        className="w-full flex items-center gap-1 px-2 py-1.5 hover:bg-muted rounded text-sm"
                      >
                        {expandedDatabases.has(nsKey) ? (
                          <ChevronDown className="h-4 w-4" />
                        ) : (
                          <ChevronRight className="h-4 w-4" />
                        )}
                        <Database className={cn("h-4 w-4", getQualityColor(nsData.quality))} />
                        {namespace}
                        <span className="text-xs text-muted-foreground ml-1">
                          ({nsData.tables.length + (nsData.views?.length || 0)})
                        </span>
                      </button>

                      {/* Table and View level */}
                      {expandedDatabases.has(nsKey) && (
                        <div className="ml-4">
                          {nsData.tables.map((tableName) => {
                            const tableId = `${domain}.${namespace}.${tableName}`;
                            const isSelected = value === tableId;
                            return (
                              <button
                                key={tableId}
                                type="button"
                                onClick={() => onChange(tableId)}
                                className={cn(
                                  "w-full flex items-center gap-2 px-2 py-1.5 rounded text-sm text-left",
                                  isSelected
                                    ? "bg-primary text-primary-foreground"
                                    : "hover:bg-muted"
                                )}
                              >
                                <Table className="h-4 w-4" />
                                {tableName}
                              </button>
                            );
                          })}
                          {nsData.views?.map((viewName) => {
                            const viewId = `${domain}.${namespace}.${viewName}`;
                            const isSelected = value === viewId;
                            return (
                              <button
                                key={`view-${viewId}`}
                                type="button"
                                onClick={() => onChange(viewId)}
                                className={cn(
                                  "w-full flex items-center gap-2 px-2 py-1.5 rounded text-sm text-left",
                                  isSelected
                                    ? "bg-primary text-primary-foreground"
                                    : "hover:bg-muted"
                                )}
                              >
                                <Eye className={cn(
                                  "h-4 w-4",
                                  isSelected ? "text-primary-foreground" : "text-purple-500"
                                )} />
                                {viewName}
                              </button>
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
    </div>
  );
}
