import { useCallback, useEffect, useRef, useState } from "preact/hooks";
import type { ComponentChildren } from "preact";
import type { Bridge } from "../bridge";
import { Icon } from "../icons";
import { STORAGE_TOOL, bucketContext, clockText, overviewContext, statusClass, storageOf, tierOrder, type Bucket, type StorageView } from "./model";

/** A launch result the host handed the app (seq makes a repeat delivery a new value). */
export interface Incoming {
  seq: number;
  view: StorageView;
}

interface Props {
  bridge: Bridge;
  incoming: Incoming | null;
}

function TierBadge({ tier, covered }: { tier: string; covered: boolean }) {
  return (
    <span class={`badge ${covered ? "covered" : "uncovered"}`} aria-label={`${tier} ${covered ? "covered" : "not covered"}`}>
      {tier} {covered ? "✓" : "✗"}
    </span>
  );
}

function StatusBadge({ status }: { status: string | undefined }) {
  return <span class={`badge ${statusClass(status)}`}>{status ?? "unknown"}</span>;
}

function Tiles({ view }: { view: StorageView }) {
  const tiers = tierOrder(view.tier_coverage);
  return (
    <section class="tiles" aria-label="Storage summary">
      <div class="tile">
        <span class="muted small">Buckets</span>
        <strong class="tile-value">{view.bucket_count}</strong>
      </div>
      <div class="tile">
        <span class="muted small">Default bucket</span>
        <span class="tile-value">{view.default_bucket ? <code>{view.default_bucket}</code> : "—"}</span>
      </div>
      <div class="tile tile-wide">
        <span class="muted small">Tier coverage</span>
        <span class="tile-value badges">
          {tiers.length === 0 ? "—" : tiers.map((t) => <TierBadge key={t} tier={t} covered={view.tier_coverage[t] === true} />)}
        </span>
      </div>
    </section>
  );
}

function BucketTable({ buckets, selected, onSelect }: { buckets: Bucket[]; selected: string | null; onSelect: (b: Bucket) => void }) {
  if (buckets.length === 0) return <p class="muted">No buckets.</p>;
  const onKeyDown = (e: KeyboardEvent, b: Bucket) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      onSelect(b);
    }
  };
  return (
    <table class="buckets" role="grid" aria-label="Storage buckets">
      <thead>
        <tr><th>Name</th><th>S3 bucket</th><th>Category</th><th>Tiers</th><th>Priority</th><th>Status</th></tr>
      </thead>
      <tbody>
        {buckets.map((b) => (
          <tr key={b.id} class={`bucket-row ${b.id === selected ? "selected" : ""}`} aria-selected={b.id === selected} tabIndex={0}
            onClick={() => onSelect(b)} onKeyDown={(e) => onKeyDown(e, b)}>
            <td>
              {b.name}
              {b.is_default && <span class="star" title="Default bucket" aria-label="default bucket"> ★</span>}
            </td>
            <td><code>{b.bucket_name}</code></td>
            <td>{b.category ?? "—"}</td>
            <td class="badges">{b.tiers.map((t) => <span key={t} class="badge">{t}</span>)}</td>
            <td>{b.priority}</td>
            <td><StatusBadge status={b.status} /></td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function BucketDetails({ bucket: b }: { bucket: Bucket }) {
  const rows: [string, ComponentChildren][] = [
    ["S3 bucket", <code>{b.bucket_name}</code>],
    ["Endpoint", <code>{b.endpoint}</code>],
    ["Region", b.region ?? "—"],
    ["Warehouse prefix", b.warehouse_prefix ? <code>{b.warehouse_prefix}</code> : "—"],
    ["Priority", String(b.priority)],
    ["Category", b.category ?? "—"],
    ["Tiers", b.tiers.length > 0 ? <span class="badges">{b.tiers.map((t) => <span key={t} class="badge">{t}</span>)}</span> : "—"],
    ["Status", <StatusBadge status={b.status} />],
    ["Default", b.is_default ? "yes" : "no"],
    ["Credentials", b.has_custom_credentials ? "custom credentials" : "platform credentials"],
  ];
  return (
    <div class="detail">
      <div class="detail-head"><span class="ident">{b.name}</span></div>
      <dl class="props">
        {rows.map(([label, value]) => (
          <div key={label} class="prop"><dt class="muted">{label}</dt><dd>{value}</dd></div>
        ))}
      </dl>
      {b.description && <p class="description">{b.description}</p>}
    </div>
  );
}

/**
 * Catalyst Storage (CAT-248): the lake's S3 buckets, their tier routing and
 * coverage. Loads come from open_storage (launch result, Refresh, the
 * "Show disabled" toggle); every successful load and every selection
 * publishes model context.
 */
export function Storage({ bridge, incoming }: Props) {
  const [view, setView] = useState<StorageView | null>(null);
  const [includeDisabled, setIncludeDisabled] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);
  const latest = useRef(0); // the load whose answer may still land

  const accept = useCallback(
    (next: StorageView) => {
      const at = new Date();
      setView(next);
      setIncludeDisabled(next.include_disabled);
      setUpdatedAt(at);
      setError(null);
      setSelected((id) => (id !== null && next.buckets.some((b) => b.id === id) ? id : null));
      // Silent, last write wins: a failure here must not break the UI.
      bridge.updateModelContext(overviewContext(next, at)).catch(() => undefined);
    },
    [bridge],
  );

  useEffect(() => {
    if (!incoming) return;
    latest.current++; // a host delivery supersedes any load still in flight
    setLoading(false);
    accept(incoming.view);
  }, [incoming, accept]);

  const load = useCallback(
    async (include: boolean) => {
      const id = ++latest.current;
      setLoading(true);
      const r = await bridge.callTool<unknown>(STORAGE_TOOL, { include_disabled: include });
      if (latest.current !== id) return; // superseded
      setLoading(false);
      if (r.ok) accept({ ...storageOf(r.value), include_disabled: include });
      else setError(r.error); // keep the last good list
    },
    [bridge, accept],
  );

  const select = useCallback(
    (b: Bucket) => {
      setSelected(b.id);
      bridge.updateModelContext(bucketContext(b)).catch(() => undefined);
    },
    [bridge],
  );

  const bucket = view?.buckets.find((b) => b.id === selected) ?? null;
  return (
    <div class="storage">
      <header class="bar">
        <span class="wordmark">Catalyst · Storage</span>
        <span style="flex:1" />
        {updatedAt && <span class="muted small" aria-live="polite">updated {clockText(updatedAt)}</span>}
        <button type="button" class={`ghost toggle ${includeDisabled ? "on" : ""}`} aria-pressed={includeDisabled} disabled={loading}
          onClick={() => void load(!includeDisabled)} title="Include disabled buckets">
          Show disabled
        </button>
        <button type="button" class="ghost" onClick={() => void load(includeDisabled)} disabled={loading} title="Refresh" aria-label="Refresh">
          <Icon name="refresh" title="Refresh" />
        </button>
      </header>
      {error && <p role="alert" class="error">{error}</p>}
      {view === null ? (
        <p class="muted pad">{loading ? "Loading…" : "Waiting for storage from the host…"}</p>
      ) : (
        <>
          <Tiles view={view} />
          <div class="panes">
            <div class="list">
              <BucketTable buckets={view.buckets} selected={selected} onSelect={select} />
            </div>
            <div class="details">
              {bucket ? <BucketDetails bucket={bucket} /> : <p class="muted">Select a bucket to see its details.</p>}
            </div>
          </div>
        </>
      )}
    </div>
  );
}
