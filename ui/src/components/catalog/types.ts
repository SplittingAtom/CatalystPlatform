export interface CatalogTree {
  [catalog: string]: {
    namespaces: {
      [namespace: string]: {
        tables: string[];
        views: string[];
        quality?: string;
      };
    };
  };
}

// View data cache keyed by "catalog.namespace.viewName"
export interface ViewCache {
  [key: string]: import("@/types/views").ViewSummary;
}

export type SelectionType = "none" | "catalog" | "namespace" | "table" | "view";

export interface Selection {
  type: SelectionType;
  catalog?: string;
  namespace?: string;
  table?: string;
  view?: string;
}
