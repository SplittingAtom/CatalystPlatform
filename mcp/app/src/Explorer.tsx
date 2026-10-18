import { useCallback, useEffect, useRef, useState } from "preact/hooks";
import type { Bridge } from "./bridge";
import { Details, type DetailState } from "./Details";
import { Icon } from "./icons";
import {
  PREVIEW_ROWS,
  TOOLS,
  catalogsOf,
  columnsOf,
  matches,
  modelContextFor,
  namespacesOf,
  objectsOf,
  previewOf,
  validSelection,
  type Catalog,
  type Selection,
} from "./model";
import { catalogNodes, updateCatalog, updateNamespace, type CatalogNode, type NamespaceNode } from "./tree";

interface Props {
  bridge: Bridge;
  /** Catalogs from open_lakehouse_explorer's tool result; null until it arrives. */
  catalogs: Catalog[] | null;
}

export function Explorer({ bridge, catalogs }: Props) {
  const [nodes, setNodes] = useState<CatalogNode[]>([]);
  const [filter, setFilter] = useState("");
  const [detail, setDetail] = useState<DetailState | null>(null);
  const [fullscreen, setFullscreen] = useState(false);
  const [refreshError, setRefreshError] = useState<string | null>(null);
  const inflight = useRef(new Set<string>()); // guards "exactly one call per expansion"
  const latest = useRef<Selection | null>(null); // the selection whose answers may still land

  useEffect(() => {
    if (catalogs) setNodes(catalogNodes(catalogs));
  }, [catalogs]);

  const toggleCatalog = useCallback(
    async (name: string) => {
      const node = nodes.find((n) => n.catalog.name === name);
      if (!node) return;
      setNodes((ns) => updateCatalog(ns, name, (c) => ({ ...c, open: !c.open })));
      if (node.open || node.namespaces.state !== "idle" || inflight.current.has(name)) return;
      inflight.current.add(name);
      setNodes((ns) => updateCatalog(ns, name, (c) => ({ ...c, namespaces: { state: "loading" } })));
      const r = await bridge.callTool<unknown>(TOOLS.namespaces, { catalog: name });
      inflight.current.delete(name);
      setNodes((ns) =>
        updateCatalog(ns, name, (c) => ({
          ...c,
          namespaces: r.ok
            ? { state: "ready", items: namespacesOf(r.value).map((n): NamespaceNode => ({ ns: n, open: false, objects: { state: "idle" } })) }
            : { state: "error", error: r.error },
        })),
      );
    },
    [nodes, bridge],
  );

  const toggleNamespace = useCallback(
    async (catalog: string, ns: string) => {
      const c = nodes.find((n) => n.catalog.name === catalog);
      const node = c?.namespaces.state === "ready" ? c.namespaces.items.find((n) => n.ns.name === ns) : undefined;
      if (!node) return;
      const key = `${catalog}.${ns}`;
      setNodes((all) => updateNamespace(all, catalog, ns, (n) => ({ ...n, open: !n.open })));
      if (node.open || node.objects.state !== "idle" || inflight.current.has(key)) return;
      inflight.current.add(key);
      setNodes((all) => updateNamespace(all, catalog, ns, (n) => ({ ...n, objects: { state: "loading" } })));
      const r = await bridge.callTool<unknown>(TOOLS.objects, { catalog, namespace: ns });
      inflight.current.delete(key);
      setNodes((all) =>
        updateNamespace(all, catalog, ns, (n) => {
          if (!r.ok) return { ...n, objects: { state: "error", error: r.error } };
          const { quality, objects } = objectsOf(r.value);
          return { ...n, quality, objects: { state: "ready", items: objects } };
        }),
      );
    },
    [nodes, bridge],
  );

  const select = useCallback(
    async (sel: Selection) => {
      if (!validSelection(sel)) return;
      latest.current = sel;
      setDetail({ sel, columns: { state: "loading" }, preview: { state: "loading" } });
      const [described, previewed] = await Promise.all([
        bridge.callTool<unknown>(TOOLS.describe, { namespace: `${sel.catalog}.${sel.namespace}`, table_name: sel.name }),
        bridge.callTool<unknown>(TOOLS.preview, { catalog: sel.catalog, namespace: sel.namespace, name: sel.name, limit: PREVIEW_ROWS }),
      ]);
      if (latest.current !== sel) return; // the user moved on; a stale answer must not win
      const columns = described.ok ? columnsOf(described.value) : [];
      setDetail((d) =>
        d && d.sel === sel
          ? {
              sel,
              columns: described.ok ? { state: "ready", items: columns } : { state: "error", error: described.error },
              preview: previewed.ok ? { state: "ready", value: previewOf(previewed.value) } : { state: "error", error: previewed.error },
            }
          : d,
      );
      // Silent, last write wins (spec M11). A failure here must not break the UI.
      bridge.updateModelContext(modelContextFor(sel, columns)).catch(() => undefined);
    },
    [bridge],
  );

  const refresh = useCallback(async () => {
    setRefreshError(null);
    const r = await bridge.callTool<unknown>(TOOLS.open, {});
    if (r.ok) {
      inflight.current.clear();
      setNodes(catalogNodes(catalogsOf(r.value)));
    } else {
      setRefreshError(r.error);
    }
  }, [bridge]);

  const toggleFullscreen = useCallback(async () => {
    const mode = await bridge.requestDisplayMode(fullscreen ? "inline" : "fullscreen").catch(() => (fullscreen ? "fullscreen" : "inline"));
    setFullscreen(mode === "fullscreen");
  }, [bridge, fullscreen]);

  return (
    <div class={`explorer ${fullscreen ? "is-fullscreen" : ""}`}>
      <header class="bar">
        <span class="wordmark">Catalyst · Lakehouse</span>
        <label class="filter">
          <Icon name="search" title="Filter" />
          <input type="search" placeholder="Filter loaded items" value={filter} aria-label="Filter loaded items"
            onInput={(e) => setFilter((e.target as HTMLInputElement).value)} />
        </label>
        <button type="button" class="ghost" onClick={refresh} title="Refresh" aria-label="Refresh">
          <Icon name="refresh" title="Refresh" />
        </button>
        {bridge.canFullscreen() && (
          <button type="button" class="ghost" onClick={toggleFullscreen} title={fullscreen ? "Exit full screen" : "Full screen"}
            aria-label={fullscreen ? "Exit full screen" : "Full screen"}>
            <Icon name="expand" title={fullscreen ? "Exit full screen" : "Full screen"} />
          </button>
        )}
      </header>
      {refreshError && <p class="error" role="alert">{refreshError}</p>}
      <div class="panes">
        <nav class="tree" aria-label="Lake">
          {catalogs === null ? (
            <p class="muted">Loading catalogs…</p>
          ) : (
            <ul role="tree">
              {nodes.map((c) => (
                <CatalogRow key={c.catalog.name} node={c} filter={filter} selected={detail?.sel}
                  onToggle={toggleCatalog} onToggleNamespace={toggleNamespace} onSelect={select} />
              ))}
            </ul>
          )}
        </nav>
        <section class="details" aria-live="polite">
          {detail ? <Details state={detail} onUseInChat={(text) => bridge.sendMessage(text).catch(() => undefined)} /> : <p class="muted">Select a table or view to see its schema and sample rows.</p>}
        </section>
      </div>
    </div>
  );
}

interface CatalogRowProps {
  node: CatalogNode;
  filter: string;
  selected: Selection | undefined;
  onToggle: (name: string) => void;
  onToggleNamespace: (catalog: string, ns: string) => void;
  onSelect: (sel: Selection) => void;
}

function visibleNamespaces(node: CatalogNode, filter: string): NamespaceNode[] {
  if (node.namespaces.state !== "ready") return [];
  if (matches(node.catalog.name, filter)) return node.namespaces.items;
  return node.namespaces.items.filter(
    (n) => matches(n.ns.name, filter) || (n.objects.state === "ready" && n.objects.items.some((o) => matches(o.name, filter))),
  );
}

function CatalogRow({ node, filter, selected, onToggle, onToggleNamespace, onSelect }: CatalogRowProps) {
  const namespaces = visibleNamespaces(node, filter);
  if (!matches(node.catalog.name, filter) && namespaces.length === 0) return null;
  const open = node.open || (filter.trim() !== "" && namespaces.length > 0);
  return (
    <li role="treeitem" aria-expanded={open}>
      <button type="button" class="row" onClick={() => onToggle(node.catalog.name)}>
        <Icon name="chevron" title={open ? "Collapse" : "Expand"} class={open ? "open" : ""} />
        <Icon name="catalog" title="Catalog" />
        <span class="name">{node.catalog.name}</span>
        <span class="count" title="Namespaces">{node.catalog.namespace_count}</span>
      </button>
      {open && (
        <ul role="group">
          {node.namespaces.state === "loading" && <li class="muted indent">Loading…</li>}
          {node.namespaces.state === "error" && <li class="error indent">{node.namespaces.error}</li>}
          {namespaces.map((n) => (
            <NamespaceRow key={n.ns.name} catalog={node.catalog.name} node={n} filter={matches(node.catalog.name, filter) ? "" : filter}
              selected={selected} onToggle={onToggleNamespace} onSelect={onSelect} />
          ))}
        </ul>
      )}
    </li>
  );
}

interface NamespaceRowProps {
  catalog: string;
  node: NamespaceNode;
  filter: string;
  selected: Selection | undefined;
  onToggle: (catalog: string, ns: string) => void;
  onSelect: (sel: Selection) => void;
}

function NamespaceRow({ catalog, node, filter, selected, onToggle, onSelect }: NamespaceRowProps) {
  const own = matches(node.ns.name, filter);
  const objects = node.objects.state === "ready" ? node.objects.items.filter((o) => own || matches(o.name, filter)) : [];
  const open = node.open || (filter.trim() !== "" && !own && objects.length > 0);
  return (
    <li role="treeitem" aria-expanded={open}>
      <button type="button" class="row indent" onClick={() => onToggle(catalog, node.ns.name)}>
        <Icon name="chevron" title={open ? "Collapse" : "Expand"} class={open ? "open" : ""} />
        <Icon name="namespace" title="Namespace" />
        <span class="name">{node.ns.name}</span>
        {node.quality && <span class="badge" title="Quality tier">{node.quality}</span>}
      </button>
      {open && (
        <ul role="group">
          {node.objects.state === "loading" && <li class="muted indent2">Loading…</li>}
          {node.objects.state === "error" && <li class="error indent2">{node.objects.error}</li>}
          {node.objects.state === "ready" && objects.length === 0 && <li class="muted indent2">Empty</li>}
          {objects.map((o) => {
            const sel = { catalog, namespace: node.ns.name, name: o.name, kind: o.kind };
            const isSel = selected?.catalog === catalog && selected.namespace === node.ns.name && selected.name === o.name;
            return (
              <li key={o.name} role="treeitem" aria-selected={isSel}>
                <button type="button" class={`row indent2 ${isSel ? "selected" : ""}`} onClick={() => onSelect(sel)}>
                  <Icon name={o.kind === "view" ? "view" : "table"} title={o.kind === "view" ? "View" : "Table"} />
                  <span class="name">{o.name}</span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </li>
  );
}
