"use client";

/**
 * CatalogPickerPopover
 * Shared popover for picking tables and views from the catalog tree.
 * Used by join-form, save-to-existing-form, concat-form, etc.
 */

import { useState, useEffect, useCallback, useRef } from "react";
import {
  Database,
  Table,
  Eye,
  ChevronRight,
  ChevronDown,
  Loader2,
  Search,
} from "lucide-react";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { getCatalogTree } from "@/lib/api";
import { listViews } from "@/lib/views-api";
import { cn } from "@/lib/utils";

interface CatalogPickerPopoverProps {
  onSelect: (identifier: string) => void;
  includeViews?: boolean;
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

const QUALITY_COLORS: Record<string, string> = {
  gold: "text-yellow-500",
  silver: "text-slate-400",
  bronze: "text-amber-600",
  sandbox: "text-purple-500",
};

export function CatalogPickerPopover({
  onSelect,
  includeViews = true,
  placeholder = "Browse catalog...",
}: CatalogPickerPopoverProps) {
  const [open, setOpen] = useState(false);
  const [tree, setTree] = useState<CatalogTree | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [search, setSearch] = useState("");
  const loadedRef = useRef(false);

  const loadTree = useCallback(async () => {
    if (loadedRef.current) return;
    loadedRef.current = true;
    setLoading(true);
    setError(null);

    const [treeResult, viewsResult] = await Promise.all([
      getCatalogTree(),
      includeViews ? listViews({ limit: MAX_VIEWS }) : Promise.resolve({ data: null }),
    ]);

    if (treeResult.error) {
      setError(treeResult.error);
      setLoading(false);
      loadedRef.current = false;
      return;
    }

    if (treeResult.data) {
      const merged: CatalogTree = {};
      for (const [catalog, data] of Object.entries(treeResult.data.tree)) {
        merged[catalog] = { namespaces: {} };
        for (const [namespace, nsData] of Object.entries(data.namespaces)) {
          merged[catalog].namespaces[namespace] = {
            ...nsData,
            views: [],
          };
        }
      }

      if (viewsResult.data && "views" in viewsResult.data) {
        for (const view of viewsResult.data.views) {
          if (!merged[view.catalog]) {
            merged[view.catalog] = { namespaces: {} };
          }
          if (!merged[view.catalog].namespaces[view.namespace]) {
            merged[view.catalog].namespaces[view.namespace] = {
              tables: [],
              views: [],
            };
          }
          const ns = merged[view.catalog].namespaces[view.namespace];
          if (!ns.views.includes(view.name)) {
            ns.views.push(view.name);
          }
        }
      }

      setTree(merged);

      // Auto-expand if only one catalog
      const catalogs = Object.keys(merged);
      if (catalogs.length === 1) {
        setExpanded(new Set([catalogs[0]]));
      }
    }

    setLoading(false);
  }, [includeViews]);

  useEffect(() => {
    if (open) {
      loadTree();
    }
  }, [open, loadTree]);

  const handleOpenChange = (newOpen: boolean) => {
    setOpen(newOpen);
    if (!newOpen) {
      setSearch("");
    }
  };

  const toggle = (key: string) => {
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(key)) {
        next.delete(key);
      } else {
        next.add(key);
      }
      return next;
    });
  };

  const handleSelect = (identifier: string) => {
    onSelect(identifier);
    setOpen(false);
  };

  const matchesSearch = (name: string) => {
    if (!search) return true;
    return name.toLowerCase().includes(search.toLowerCase());
  };

  return (
    <Popover open={open} onOpenChange={handleOpenChange}>
      <PopoverTrigger asChild>
        <Button variant="outline" size="sm" className="h-9 px-2" type="button">
          <Search className="h-4 w-4 mr-1" />
          {placeholder}
        </Button>
      </PopoverTrigger>
      <PopoverContent className="w-80 p-0" align="start">
        <div className="p-2 border-b">
          <Input
            placeholder="Search tables and views..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="h-8 text-sm"
          />
        </div>
        <div className="max-h-64 overflow-y-auto p-1">
          {error && (
            <div className="p-2 text-sm text-red-500">
              Failed to load Neutron catalog: {error}
            </div>
          )}
          {loading && (
            <div className="flex items-center justify-center py-4 text-sm text-muted-foreground">
              <Loader2 className="h-4 w-4 mr-2 animate-spin" />
              Loading catalog...
            </div>
          )}
          {!loading && tree && Object.keys(tree).length === 0 && (
            <div className="py-4 text-sm text-muted-foreground text-center">
              No tables found
            </div>
          )}
          {tree &&
            Object.entries(tree).map(([catalog, catalogData]) => {
              // Filter check: does any item in this catalog match?
              const hasMatch = Object.entries(catalogData.namespaces).some(
                ([ns, nsData]) =>
                  matchesSearch(catalog) ||
                  matchesSearch(ns) ||
                  nsData.tables.some(matchesSearch) ||
                  nsData.views.some(matchesSearch)
              );
              if (!hasMatch) return null;

              return (
                <div key={catalog}>
                  <button
                    type="button"
                    onClick={() => toggle(catalog)}
                    className="w-full flex items-center gap-1 px-2 py-1.5 hover:bg-muted rounded text-sm font-medium"
                  >
                    {expanded.has(catalog) ? (
                      <ChevronDown className="h-3.5 w-3.5" />
                    ) : (
                      <ChevronRight className="h-3.5 w-3.5" />
                    )}
                    <Database className="h-3.5 w-3.5 text-blue-500" />
                    {catalog}
                  </button>

                  {expanded.has(catalog) && (
                    <div className="ml-4">
                      {Object.entries(catalogData.namespaces).map(
                        ([namespace, nsData]) => {
                          const nsKey = `${catalog}.${namespace}`;
                          const itemCount =
                            nsData.tables.length + nsData.views.length;
                          const nsMatch =
                            matchesSearch(catalog) ||
                            matchesSearch(namespace) ||
                            nsData.tables.some(matchesSearch) ||
                            nsData.views.some(matchesSearch);
                          if (!nsMatch) return null;

                          return (
                            <div key={nsKey}>
                              <button
                                type="button"
                                onClick={() => toggle(nsKey)}
                                className="w-full flex items-center gap-1 px-2 py-1.5 hover:bg-muted rounded text-sm"
                              >
                                {expanded.has(nsKey) ? (
                                  <ChevronDown className="h-3.5 w-3.5" />
                                ) : (
                                  <ChevronRight className="h-3.5 w-3.5" />
                                )}
                                <Database
                                  className={cn(
                                    "h-3.5 w-3.5",
                                    QUALITY_COLORS[nsData.quality || ""] ||
                                      "text-muted-foreground"
                                  )}
                                />
                                {namespace}
                                <span className="text-xs text-muted-foreground ml-1">
                                  ({itemCount})
                                </span>
                              </button>

                              {expanded.has(nsKey) && (
                                <div className="ml-4">
                                  {nsData.tables
                                    .filter(matchesSearch)
                                    .map((tableName) => {
                                      const id = `${catalog}.${namespace}.${tableName}`;
                                      return (
                                        <button
                                          key={id}
                                          type="button"
                                          onClick={() => handleSelect(id)}
                                          className="w-full flex items-center gap-2 px-2 py-1.5 rounded text-sm text-left hover:bg-muted"
                                        >
                                          <Table className="h-3.5 w-3.5" />
                                          {tableName}
                                        </button>
                                      );
                                    })}
                                  {nsData.views
                                    .filter(matchesSearch)
                                    .map((viewName) => {
                                      const id = `${catalog}.${namespace}.${viewName}`;
                                      return (
                                        <button
                                          key={`view-${id}`}
                                          type="button"
                                          onClick={() => handleSelect(id)}
                                          className="w-full flex items-center gap-2 px-2 py-1.5 rounded text-sm text-left hover:bg-muted"
                                        >
                                          <Eye className="h-3.5 w-3.5 text-purple-500" />
                                          {viewName}
                                        </button>
                                      );
                                    })}
                                </div>
                              )}
                            </div>
                          );
                        }
                      )}
                    </div>
                  )}
                </div>
              );
            })}
        </div>
      </PopoverContent>
    </Popover>
  );
}
