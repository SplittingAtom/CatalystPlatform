// Lazy tree state: catalogs -> namespaces -> objects. Each node's children
// are fetched by exactly one tools/call, the first time it is expanded
// (spec M11); later expansions reuse what was loaded.
import type { Catalog, LakeObject, Namespace } from "./model";

export type Load<T> = { state: "idle" } | { state: "loading" } | { state: "ready"; items: T[] } | { state: "error"; error: string };

export interface NamespaceNode {
  ns: Namespace;
  open: boolean;
  quality?: string;
  objects: Load<LakeObject>;
}

export interface CatalogNode {
  catalog: Catalog;
  open: boolean;
  namespaces: Load<NamespaceNode>;
}

export function catalogNodes(catalogs: Catalog[]): CatalogNode[] {
  return catalogs.map((catalog) => ({ catalog, open: false, namespaces: { state: "idle" } }));
}

/** Returns a copy of nodes with one catalog replaced (immutable updates). */
export function updateCatalog(nodes: CatalogNode[], name: string, f: (n: CatalogNode) => CatalogNode): CatalogNode[] {
  return nodes.map((n) => (n.catalog.name === name ? f(n) : n));
}

export function updateNamespace(nodes: CatalogNode[], catalog: string, ns: string, f: (n: NamespaceNode) => NamespaceNode): CatalogNode[] {
  return updateCatalog(nodes, catalog, (c) =>
    c.namespaces.state !== "ready" ? c : { ...c, namespaces: { state: "ready", items: c.namespaces.items.map((n) => (n.ns.name === ns ? f(n) : n)) } },
  );
}
