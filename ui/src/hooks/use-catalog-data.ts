"use client";

import { useState, useEffect, useCallback } from "react";
import { getCatalogTree } from "@/lib/api";
import { listViews } from "@/lib/views-api";
import type { ViewSummary } from "@/types/views";
import { useAuth } from "@/components/auth/auth-provider";
import { LIMITS } from "@/lib/constants";

// ============================================================================
// Types
// ============================================================================

export interface CatalogTreeNamespace {
  tables: string[];
  views: string[];
  quality?: string;
}

export interface CatalogTree {
  [catalog: string]: {
    namespaces: {
      [namespace: string]: CatalogTreeNamespace;
    };
  };
}

export interface ViewCache {
  [key: string]: ViewSummary;
}

export interface UseCatalogDataResult {
  /** Catalog tree with views merged into namespaces */
  tree: CatalogTree;
  /** View cache keyed by "catalog.namespace.viewName" */
  viewCache: ViewCache;
  /** Flat list of fully-qualified names ("catalog.namespace.table") */
  allNames: string[];
  /** Whether data is currently loading */
  loading: boolean;
  /** Reload catalog data */
  refresh: () => Promise<void>;
}

// ============================================================================
// Hook
// ============================================================================

/**
 * Unified hook for loading catalog tree data with views.
 *
 * Replaces duplicated loading logic in:
 * - sql-editor.tsx (flat name list for autocomplete)
 * - visual-pipeline.tsx (tree with views for table selector)
 * - catalog-tab.tsx (tree with views + view cache)
 *
 * Automatically reloads when auth state changes.
 */
export function useCatalogData(): UseCatalogDataResult {
  const { user, isLoading: authLoading } = useAuth();
  const [tree, setTree] = useState<CatalogTree>({});
  const [viewCache, setViewCache] = useState<ViewCache>({});
  const [allNames, setAllNames] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);

  const loadCatalog = useCallback(async () => {
    setLoading(true);
    try {
      const [treeResult, viewsResult] = await Promise.all([
        getCatalogTree(),
        listViews({ limit: LIMITS.VIEWS_FETCH }),
      ]);

      const mergedTree: CatalogTree = {};
      const names: string[] = [];
      const cache: ViewCache = {};

      // Build tree from catalog data
      if (treeResult.data) {
        for (const [catalog, data] of Object.entries(treeResult.data.tree)) {
          mergedTree[catalog] = { namespaces: {} };
          for (const [namespace, nsData] of Object.entries(data.namespaces)) {
            mergedTree[catalog].namespaces[namespace] = {
              ...nsData,
              views: [],
            };
            for (const table of nsData.tables) {
              names.push(`${catalog}.${namespace}.${table}`);
            }
          }
        }
      }

      // Merge views into tree
      if (viewsResult.data?.views) {
        for (const view of viewsResult.data.views) {
          const key = `${view.catalog}.${view.namespace}.${view.name}`;
          cache[key] = view;
          names.push(key);

          if (!mergedTree[view.catalog]) {
            mergedTree[view.catalog] = { namespaces: {} };
          }
          if (!mergedTree[view.catalog].namespaces[view.namespace]) {
            mergedTree[view.catalog].namespaces[view.namespace] = {
              tables: [],
              views: [],
            };
          }
          const ns = mergedTree[view.catalog].namespaces[view.namespace];
          if (!ns.views.includes(view.name)) {
            ns.views.push(view.name);
          }
        }
      }

      setTree(mergedTree);
      setViewCache(cache);
      setAllNames(names);
    } finally {
      setLoading(false);
    }
  }, []);

  // Reload when auth state changes
  useEffect(() => {
    if (!authLoading) {
      loadCatalog();
    }
  }, [user?.id, authLoading, loadCatalog]);

  return { tree, viewCache, allNames, loading, refresh: loadCatalog };
}
