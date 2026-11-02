import { useCallback, useEffect, useRef, useState } from "preact/hooks";
import type { Bridge } from "../bridge";
import { Icon } from "../icons";
import { TOOLS, catalogsOf, namespacesOf, objectsOf, pickContent, pickText, type Catalog, type PickTarget } from "../model";
import { catalogNodes, updateCatalog, updateNamespace, type CatalogNode, type NamespaceNode } from "../tree";

interface Props {
  bridge: Bridge;
  /** Catalogs from open_lakehouse_picker's tool result; null until it arrives. */
  catalogs: Catalog[] | null;
}

/**
 * Lakehouse Picker (CAT-241): the Explorer's lazy tree without the details
 * pane. The chevron expands a node (one tools/call per first expansion); the
 * name inserts the backticked identifier into the chat via ui/message, with a
 * resource_link after it so hosts that render chips (Kobe) know the item's kind.
 */
export function Picker({ bridge, catalogs }: Props) {
  const [nodes, setNodes] = useState<CatalogNode[]>([]);
  const [status, setStatus] = useState<{ text: string; error: boolean } | null>(null);
  const [refreshError, setRefreshError] = useState<string | null>(null);
  const inflight = useRef(new Set<string>());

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

  const pick = useCallback(
    async (target: PickTarget) => {
      const text = pickText(target);
      try {
        await bridge.sendMessage(pickContent(target));
        setStatus({ text: `Inserted ${text}`, error: false });
      } catch (err) {
        setStatus({ text: err instanceof Error ? err.message : "The host did not accept the insert.", error: true });
      }
    },
    [bridge],
  );

  const refresh = useCallback(async () => {
    setRefreshError(null);
    const r = await bridge.callTool<unknown>(TOOLS.picker, {});
    if (r.ok) {
      inflight.current.clear();
      setNodes(catalogNodes(catalogsOf(r.value)));
    } else {
      setRefreshError(r.error);
    }
  }, [bridge]);

  return (
    <div class="explorer picker">
      <header class="bar">
        <span class="wordmark">Catalyst · Picker</span>
        <span class="muted small" style="flex:1">Click a name to insert it into the chat</span>
        <button type="button" class="ghost" onClick={refresh} title="Refresh" aria-label="Refresh">
          <Icon name="refresh" title="Refresh" />
        </button>
      </header>
      {refreshError && <p class="error" role="alert">{refreshError}</p>}
      {status && <p class={`status ${status.error ? "error" : "muted"}`} role="status">{status.text}</p>}
      <nav class="tree picker-tree" aria-label="Lake">
        {catalogs === null ? (
          <p class="muted">Loading catalogs…</p>
        ) : (
          <ul role="tree">
            {nodes.map((c) => (
              <li key={c.catalog.name} role="treeitem" aria-expanded={c.open}>
                <div class="row">
                  <button type="button" class="toggle" onClick={() => toggleCatalog(c.catalog.name)} aria-label={c.open ? `Collapse ${c.catalog.name}` : `Expand ${c.catalog.name}`}>
                    <Icon name="chevron" title={c.open ? "Collapse" : "Expand"} class={c.open ? "open" : ""} />
                  </button>
                  <button type="button" class="pick" onClick={() => pick({ kind: "catalog", catalog: c.catalog.name })} title={`Insert ${pickText({ kind: "catalog", catalog: c.catalog.name })}`}>
                    <Icon name="catalog" title="Catalog" />
                    <span class="name">{c.catalog.name}</span>
                    <span class="count" title="Namespaces">{c.catalog.namespace_count}</span>
                  </button>
                </div>
                {c.open && (
                  <ul role="group">
                    {c.namespaces.state === "loading" && <li class="muted indent">Loading…</li>}
                    {c.namespaces.state === "error" && <li class="error indent">{c.namespaces.error}</li>}
                    {c.namespaces.state === "ready" && c.namespaces.items.map((n) => (
                      <li key={n.ns.name} role="treeitem" aria-expanded={n.open}>
                        <div class="row indent">
                          <button type="button" class="toggle" onClick={() => toggleNamespace(c.catalog.name, n.ns.name)} aria-label={n.open ? `Collapse ${n.ns.name}` : `Expand ${n.ns.name}`}>
                            <Icon name="chevron" title={n.open ? "Collapse" : "Expand"} class={n.open ? "open" : ""} />
                          </button>
                          <button type="button" class="pick" onClick={() => pick({ kind: "namespace", catalog: c.catalog.name, namespace: n.ns.name })}
                            title={`Insert ${pickText({ kind: "namespace", catalog: c.catalog.name, namespace: n.ns.name })}`}>
                            <Icon name="namespace" title="Namespace" />
                            <span class="name">{n.ns.name}</span>
                            {n.quality && <span class="badge" title="Quality tier">{n.quality}</span>}
                          </button>
                        </div>
                        {n.open && (
                          <ul role="group">
                            {n.objects.state === "loading" && <li class="muted indent2">Loading…</li>}
                            {n.objects.state === "error" && <li class="error indent2">{n.objects.error}</li>}
                            {n.objects.state === "ready" && n.objects.items.length === 0 && <li class="muted indent2">Empty</li>}
                            {n.objects.state === "ready" && n.objects.items.map((o) => {
                              const target: PickTarget = { kind: o.kind, catalog: c.catalog.name, namespace: n.ns.name, name: o.name };
                              return (
                                <li key={o.name} role="treeitem">
                                  <button type="button" class="pick leaf indent" onClick={() => pick(target)} title={`Insert ${pickText(target)}`}>
                                    <Icon name={o.kind === "view" ? "view" : "table"} title={o.kind === "view" ? "View" : "Table"} />
                                    <span class="name">{o.name}</span>
                                  </button>
                                </li>
                              );
                            })}
                          </ul>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </li>
            ))}
          </ul>
        )}
      </nav>
    </div>
  );
}
