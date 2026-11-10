import { useCallback, useEffect, useRef, useState } from "preact/hooks";
import type { Bridge } from "../../bridge";
import { Icon } from "../../icons";
import { AUTO_REFRESH_MS, STATS_TOOL, capacityOf, clockTime, figure, levelOf, statsContext, type Capacity, type Gauge } from "./model";

interface Props {
  bridge: Bridge;
  /** Capacity from open_cluster_stats' tool result; null until it arrives. */
  capacity: Capacity | null;
}

const DASH = "—";

function GaugeTile({ label, gauge }: { label: string; gauge: Gauge }) {
  const unit = gauge.unit ? ` ${gauge.unit}` : "";
  return (
    <section class="tile" aria-label={label}>
      <h3>{label}</h3>
      <div class="value">
        {gauge.used !== undefined ? figure(gauge.used) : DASH}
        <span class="muted"> / {gauge.total !== undefined ? `${figure(gauge.total)}${unit}` : DASH}</span>
      </div>
      <div class="muted small">{gauge.percent !== undefined ? `${Math.round(gauge.percent)}% used` : DASH}</div>
      {gauge.percent !== undefined && (
        <div class="meter" role="meter" aria-label={`${label} used`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(gauge.percent)}>
          <div class={`fill ${levelOf(gauge.percent)}`} style={{ width: `${gauge.percent}%` }} />
        </div>
      )}
    </section>
  );
}

function NodesTile({ nodes }: { nodes: Capacity["nodes"] }) {
  const { ready, total } = nodes;
  const down = ready !== undefined && total !== undefined ? Math.max(0, total - ready) : undefined;
  return (
    <section class="tile" aria-label="Nodes">
      <h3>
        Nodes
        {down !== undefined && (down === 0 ? <span class="badge">all ready</span> : <span class="badge down">{down} down</span>)}
      </h3>
      <div class="value">
        {ready ?? DASH}
        <span class="muted"> / {total ?? DASH}</span>
      </div>
      <div class="muted small">ready / total</div>
    </section>
  );
}

function VolumesTile({ volumes }: { volumes: Capacity["volumes"] }) {
  return (
    <section class="tile" aria-label="Volumes">
      <h3>Volumes</h3>
      <div class="value">{volumes.count ?? DASH}</div>
      <div class="muted small">{volumes.provisionedGib !== undefined ? `${figure(volumes.provisionedGib)} GiB provisioned` : DASH}</div>
    </section>
  );
}

/**
 * Foundry Cluster Stats (CAT-248): node readiness, CPU, memory and volumes
 * from get_capacity, refreshed on demand or every AUTO_REFRESH_MS while the
 * Auto toggle is on and the app is visible. Every successful load publishes
 * model context; a failed refresh keeps the last good figures on screen.
 */
export function ClusterStats({ bridge, capacity }: Props) {
  const [cap, setCap] = useState<Capacity | null>(null);
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [auto, setAuto] = useState(false);
  const inflight = useRef(false);

  const loaded = useCallback(
    (next: Capacity) => {
      const now = new Date();
      setCap(next);
      setUpdatedAt(now);
      setError(null);
      // Silent, last write wins: a failure here must not break the UI.
      bridge.updateModelContext(statsContext(next, now)).catch(() => undefined);
    },
    [bridge],
  );

  useEffect(() => {
    if (capacity) loaded(capacity);
  }, [capacity, loaded]);

  const refresh = useCallback(async () => {
    if (inflight.current) return; // never overlap calls
    inflight.current = true;
    setLoading(true);
    const r = await bridge.callTool<unknown>(STATS_TOOL, {});
    inflight.current = false;
    setLoading(false);
    if (r.ok) loaded(capacityOf(r.value));
    else setError(r.error);
  }, [bridge, loaded]);

  useEffect(() => {
    if (!auto) return;
    const timer = setInterval(() => {
      if (document.visibilityState === "hidden" || inflight.current) return; // skip this tick
      void refresh();
    }, AUTO_REFRESH_MS);
    return () => clearInterval(timer);
  }, [auto, refresh]);

  return (
    <div class="stats">
      <header class="bar">
        <span class="wordmark">Foundry · Cluster</span>
        <span class="updated muted small" aria-live="polite">{updatedAt ? `updated ${clockTime(updatedAt)}` : loading ? "Loading…" : ""}</span>
        <button type="button" class="ghost toggle" aria-pressed={auto} onClick={() => setAuto((a) => !a)}
          title={auto ? `Stop refreshing every ${AUTO_REFRESH_MS / 1000} s` : `Refresh every ${AUTO_REFRESH_MS / 1000} s`}>
          Auto
        </button>
        <button type="button" class="ghost" onClick={() => void refresh()} disabled={loading} title="Refresh" aria-label="Refresh">
          <Icon name="refresh" title="Refresh" />
        </button>
      </header>
      {error && <p role="alert" class="error">{error}</p>}
      {cap === null ? (
        <p class="muted unavailable">Loading cluster capacity…</p>
      ) : !cap.metricsAvailable ? (
        <p class="muted unavailable">Capacity data is unavailable: compute reported no nodes (its metrics source is probably down).</p>
      ) : (
        <div class="tiles">
          <NodesTile nodes={cap.nodes} />
          <GaugeTile label="CPU" gauge={cap.cpu} />
          <GaugeTile label="Memory" gauge={cap.memory} />
          <VolumesTile volumes={cap.volumes} />
        </div>
      )}
    </div>
  );
}
