import { useCallback, useEffect, useMemo, useRef, useState } from "preact/hooks";
import type { Bridge } from "../../bridge";
import { Icon } from "../../icons";
import {
  CONTAINERS_TOOL, containerContext, containersOf, countText, filterContainers, statusClass, useInChatText,
  type Container, type Listing,
} from "./model";

interface Props {
  bridge: Bridge;
  /** The listing from open_containers' tool result; null until it arrives. */
  listing: Listing | null;
}

const DASH = "—";

function pauseText(c: Container): string {
  return c.supportsPause === undefined ? DASH : c.supportsPause ? "yes" : "no";
}

function Details({ container: c, onUseInChat }: { container: Container; onUseInChat: () => void }) {
  return (
    <div class="detail">
      <div class="detail-head">
        <span class="ident">{c.name}</span>
        <button type="button" class="primary" onClick={onUseInChat} title="Insert this Container into the chat">
          <Icon name="chat" title="Use in chat" /> Use in chat
        </button>
      </div>
      {c.description && <p>{c.description}</p>}
      <dl>
        <dt>Slug</dt>
        <dd>{c.slug ? <code>{c.slug}</code> : DASH}</dd>
        <dt>Id</dt>
        <dd><code>{c.id}</code></dd>
        <dt>Status</dt>
        <dd><span class={`badge ${statusClass(c.status)}`}>{c.status ?? DASH}</span></dd>
        <dt>App port</dt>
        <dd>{c.appPort ?? DASH}</dd>
        <dt>Types</dt>
        <dd>{c.supportedTypes.length > 0 ? c.supportedTypes.map((t) => <span key={t} class="badge">{t}</span>) : DASH}</dd>
        <dt>Pause</dt>
        <dd>{pauseText(c)}</dd>
      </dl>
    </div>
  );
}

/**
 * Foundry Containers (CAT-248): the Containers a workspace can run, filterable,
 * with a details pane. Selecting a row publishes model context; "Use in chat"
 * sends one message naming the Container. Refresh re-runs open_containers
 * with the workspace_ref the launch result carried.
 */
export function Containers({ bridge, listing }: Props) {
  const [current, setCurrent] = useState<Listing | null>(null);
  const [query, setQuery] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (listing) setCurrent(listing);
  }, [listing]);

  const shown = useMemo(() => filterContainers(current?.containers ?? [], query), [current, query]);
  const selected = current?.containers.find((c) => c.id === selectedId) ?? null;

  const select = useCallback(
    (c: Container) => {
      setSelectedId(c.id);
      setNotice(null);
      // Silent, last write wins: a failure here must not break the UI.
      bridge.updateModelContext(containerContext(c)).catch(() => undefined);
    },
    [bridge],
  );

  const inflight = useRef(false); // a state flag would let two quick clicks both pass before the re-render
  const refresh = useCallback(async () => {
    if (inflight.current) return;
    inflight.current = true;
    setLoading(true);
    const ref = current?.workspaceRef ?? "";
    const r = await bridge.callTool<unknown>(CONTAINERS_TOOL, ref ? { workspace_ref: ref } : {});
    inflight.current = false;
    setLoading(false);
    if (r.ok) {
      setError(null);
      setCurrent(containersOf(r.value));
    } else {
      setError(r.error);
    }
  }, [bridge, current]);

  const useInChat = useCallback(async () => {
    if (!selected) return;
    try {
      await bridge.sendMessage(useInChatText(selected));
      setNotice(`Sent ${selected.name} to the chat.`);
    } catch (err) {
      setNotice(err instanceof Error ? err.message : "The host did not accept the message.");
    }
  }, [bridge, selected]);

  const onRowKey = (e: KeyboardEvent, c: Container) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      select(c);
    }
  };

  return (
    <div class="explorer containers">
      <header class="bar">
        <span class="wordmark">Foundry · Containers</span>
        <label class="filter">
          <Icon name="search" title="Filter" />
          <input type="search" value={query} placeholder="Filter containers" aria-label="Filter containers"
            onInput={(e) => setQuery((e.target as HTMLInputElement).value)} />
        </label>
        {current && <span class="count muted small">{countText(current)}</span>}
        <button type="button" class="ghost" onClick={() => void refresh()} disabled={loading} title="Refresh" aria-label="Refresh">
          <Icon name="refresh" title="Refresh" />
        </button>
      </header>
      {error && <p class="error" role="alert">{error}</p>}
      {current === null ? (
        <p class="muted" style="margin:10px">Loading Containers…</p>
      ) : current.containers.length === 0 ? (
        <p class="muted" style="margin:10px">No Containers listed.</p>
      ) : (
        <div class="panes">
          <div class="list">
            <table role="grid" aria-label="Containers">
              <thead>
                <tr><th>Name</th><th>Status</th><th>Types</th><th>Port</th><th>Pause</th></tr>
              </thead>
              <tbody>
                {shown.map((c) => (
                  <tr key={c.id} class={c.id === selectedId ? "selected" : ""} aria-selected={c.id === selectedId} tabIndex={0}
                    onClick={() => select(c)} onKeyDown={(e) => onRowKey(e, c)}>
                    <td class="name">{c.name}</td>
                    <td><span class={`badge ${statusClass(c.status)}`}>{c.status ?? DASH}</span></td>
                    <td>{c.supportedTypes.length > 0 ? c.supportedTypes.join(", ") : DASH}</td>
                    <td>{c.appPort ?? DASH}</td>
                    <td>{pauseText(c)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {shown.length === 0 && <p class="muted small" style="margin:6px 8px">No Containers match the filter.</p>}
          </div>
          <section class="details" aria-live="polite">
            {notice && <p class="muted small" role="status">{notice}</p>}
            {selected ? <Details container={selected} onUseInChat={() => void useInChat()} /> : <p class="muted">Select a Container to see its details.</p>}
          </section>
        </div>
      )}
    </div>
  );
}
