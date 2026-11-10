import { useCallback, useEffect, useRef, useState } from "preact/hooks";
import type { Bridge } from "../../bridge";
import { clockTime, levelOf } from "../stats/model";
import { RuntimeIcon } from "./icons";
import {
  ACTION_FOLLOW_UP_MS, MAX_METRICS_BATCHES, MAX_METRICS_IDS, METRICS_POLL_MS, METRICS_TOOL, RUNTIMES_TOOL, START_TOOL, STOP_TOOL,
  batches, canStart, canStop, cpuLimitMillicores, cpuText, isIdle, lifecycleRuntimeOf, memLimitMb, memText,
  mergeReadings, openedOf, percent, readingsOf, runtimesContext, statusClass,
  type Opened, type Reading, type Runtime,
} from "./model";

interface Props {
  bridge: Bridge;
  /** open_runtimes' tool result; null until it arrives. */
  opened: Opened | null;
}

type Action = "start" | "stop";

const DASH = "—";

function Meter({ label, used, limit, text, rt }: { label: string; used?: number; limit?: number; text: string; rt: Runtime }) {
  const idle = isIdle(rt.status);
  const pct = idle || rt.live?.error !== undefined ? undefined : percent(used, limit);
  return (
    <td class="metric" title={rt.live?.error}>
      <div class="meter" role="meter" aria-label={`${label} of ${rt.name}`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct !== undefined ? Math.round(pct) : undefined}>
        {pct !== undefined && <div class={`fill ${levelOf(pct)}`} style={{ width: `${pct}%` }} />}
      </div>
      {!idle && <span class="muted small">{text}</span>}
    </td>
  );
}

interface RowProps {
  rt: Runtime;
  pending?: Action;
  confirming: boolean;
  onStart: () => void;
  onStop: () => void;
  onConfirm: () => void;
  onCancel: () => void;
}

function Actions({ rt, pending, confirming, onStart, onStop, onConfirm, onCancel }: RowProps) {
  if (confirming && !pending) {
    return (
      <span class="confirm">
        <span>Stop {rt.name}?</span>
        <button type="button" class="primary" onClick={onConfirm}>Confirm</button>
        <button type="button" class="ghost" onClick={onCancel}>Cancel</button>
      </span>
    );
  }
  return (
    <>
      <button type="button" class="ghost" aria-label={`Start ${rt.name}`} title="Start" disabled={!!pending || !canStart(rt.status)} onClick={onStart}>
        <RuntimeIcon name="play" title="Start" />
      </button>
      <button type="button" class="ghost" aria-label={`Stop ${rt.name}`} title="Stop" disabled={!!pending || !canStop(rt.status)} onClick={onStop}>
        <RuntimeIcon name="stop" title="Stop" />
      </button>
      {pending && <span class="muted small">{pending === "start" ? "starting…" : "stopping…"}</span>}
    </>
  );
}

function Row(props: RowProps) {
  const { rt } = props;
  const sub = [rt.projectRef, rt.container].filter((s): s is string => s !== undefined).join(" · ");
  return (
    <tr>
      <td class="name">
        <strong>{rt.name}</strong>
        {rt.mine && <span class="badge">yours</span>}
        {sub && <div class="muted small">{sub}</div>}
      </td>
      <td><span class="badge">{rt.type ?? DASH}</span></td>
      <td><span class={`badge ${statusClass(rt.status)}`} title={rt.statusMessage}>{rt.status}</span></td>
      <Meter label="CPU" rt={rt} used={rt.live?.cpuMillicores} limit={cpuLimitMillicores(rt)} text={cpuText(rt)} />
      <Meter label="Memory" rt={rt} used={rt.live?.memoryMib} limit={memLimitMb(rt)} text={memText(rt)} />
      <td class="actions"><Actions {...props} /></td>
    </tr>
  );
}

function without<T>(record: Record<string, T>, key: string): Record<string, T> {
  return Object.fromEntries(Object.entries(record).filter(([k]) => k !== key));
}

/**
 * Foundry Runtimes (CAT-249): one workspace's Runtimes with live CPU and
 * memory meters polled from get_runtimes_metrics every METRICS_POLL_MS while
 * Auto is on and the app is visible, plus Start and (confirmed) Stop. Every
 * list load and metrics poll publishes model context; failures keep the last
 * good rows on screen.
 */
export function Runtimes({ bridge, opened }: Props) {
  const [current, setCurrent] = useState<Opened | null>(null);
  const [rows, setRows] = useState<Runtime[]>([]);
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);
  const [auto, setAuto] = useState(true);
  const [loading, setLoading] = useState(false);
  const [choosing, setChoosing] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [metricsError, setMetricsError] = useState<string | null>(null);
  const [pending, setPending] = useState<Record<string, Action>>({});
  const [confirming, setConfirming] = useState<string | null>(null);
  // Refs hold what async callbacks must read fresh: the rows, the workspace,
  // a generation that changes on every list load (stale polls are dropped),
  // and in-flight flags (a state flag would let two quick calls both pass).
  const rowsRef = useRef<Runtime[]>([]);
  const wsRef = useRef("");
  const gen = useRef(0);
  // pollGen outruns gen: a list replacement bumps both, a start/stop result bumps only pollGen,
  // so a poll that began before either never overwrites fresher rows (review CAT-249).
  const pollGen = useRef(0);
  const metricsInflight = useRef(false);
  const mounted = useRef(true);
  const listInflight = useRef(false);
  const pendingRef = useRef<ReadonlySet<string>>(new Set());
  const timers = useRef<ReadonlySet<ReturnType<typeof setTimeout>>>(new Set());

  const commit = useCallback((next: Runtime[]) => {
    rowsRef.current = next;
    setRows(next);
  }, []);

  const publish = useCallback(
    (live: boolean) => {
      // Silent, last write wins: a failure here must not break the UI.
      bridge.updateModelContext(runtimesContext(wsRef.current, rowsRef.current, { live })).catch(() => undefined);
    },
    [bridge],
  );

  const poll = useCallback(async () => {
    const ws = wsRef.current;
    const ids = rowsRef.current.map((r) => r.id);
    if (metricsInflight.current || ws === "" || ids.length === 0) return; // never overlap calls
    metricsInflight.current = true;
    const started = pollGen.current;
    let readings: Reading[] = [];
    let failure: string | null = null;
    for (const batch of batches(ids, MAX_METRICS_IDS).slice(0, MAX_METRICS_BATCHES)) {
      if (started !== pollGen.current) break; // stale: stop asking for the old rows
      const r = await bridge.callTool<unknown>(METRICS_TOOL, { workspace_ref: ws, runtime_ids: batch });
      if (r.ok) readings = [...readings, ...readingsOf(r.value)];
      else failure = r.error;
    }
    if (started !== pollGen.current) return; // the rows changed meanwhile; the newer poll owns the flag
    metricsInflight.current = false;
    if (!mounted.current) return;
    setMetricsError(failure);
    if (readings.length === 0) return;
    commit(mergeReadings(rowsRef.current, readings));
    setUpdatedAt(new Date());
    publish(true);
  }, [bridge, commit, publish]);

  const load = useCallback(
    (o: Opened) => {
      gen.current += 1;
      pollGen.current += 1;
      metricsInflight.current = false; // a poll for the old rows is abandoned, not waited for
      wsRef.current = o.workspaceRef;
      setCurrent(o);
      commit(o.runtimes);
      setPending({});
      pendingRef.current = new Set();
      setConfirming(null);
      setUpdatedAt(new Date());
      publish(false);
      void poll();
    },
    [commit, publish, poll],
  );

  useEffect(() => {
    if (opened) load(opened);
  }, [opened, load]);

  const openWorkspace = useCallback(
    async (ref: string) => {
      if (listInflight.current) return;
      listInflight.current = true;
      setLoading(true);
      const r = await bridge.callTool<unknown>(RUNTIMES_TOOL, ref ? { workspace_ref: ref } : {});
      listInflight.current = false;
      setLoading(false);
      setChoosing(null);
      if (!r.ok) return setError(r.error);
      const o = openedOf(r.value);
      if (!o) return setError("open_runtimes returned a result this app cannot read.");
      setError(null);
      load(o);
    },
    [bridge, load],
  );

  useEffect(() => {
    if (!auto) return;
    const timer = setInterval(() => {
      if (document.visibilityState === "hidden" || metricsInflight.current) return; // skip this tick
      void poll();
    }, METRICS_POLL_MS);
    return () => clearInterval(timer);
  }, [auto, poll]);

  useEffect(
    () => () => {
      mounted.current = false;
      timers.current.forEach(clearTimeout);
    },
    [],
  );

  const followUp = useCallback(() => {
    if (!mounted.current) return;
    const t = setTimeout(() => {
      timers.current = new Set([...timers.current].filter((x) => x !== t));
      void poll();
    }, ACTION_FOLLOW_UP_MS);
    timers.current = new Set([...timers.current, t]);
  }, [poll]);

  const lifecycle = useCallback(
    async (rt: Runtime, action: Action) => {
      if (pendingRef.current.has(rt.id)) return;
      pendingRef.current = new Set([...pendingRef.current, rt.id]);
      setConfirming(null);
      setPending((p) => ({ ...p, [rt.id]: action }));
      const started = gen.current;
      const base = { workspace_ref: wsRef.current, runtime_id: rt.id };
      const r = await bridge.callTool<unknown>(action === "start" ? START_TOOL : STOP_TOOL, action === "start" ? base : { ...base, confirm_self: true });
      pendingRef.current = new Set([...pendingRef.current].filter((id) => id !== rt.id));
      setPending((p) => without(p, rt.id));
      if (started !== gen.current) return; // the list was replaced meanwhile
      if (!r.ok) return setError(r.error);
      const next = lifecycleRuntimeOf(r.value);
      if (!next || next.id !== rt.id) return setError(`${action === "start" ? START_TOOL : STOP_TOOL} returned a result this app cannot read.`);
      setError(null);
      pollGen.current += 1; // a poll that began before this action must not put the old status back
      metricsInflight.current = false;
      commit(rowsRef.current.map((x) => (x.id === next.id ? next : x)));
      publish(false);
      followUp();
    },
    [bridge, commit, publish, followUp],
  );

  const options = current
    ? current.workspaces.some((w) => w.ref === current.workspaceRef) || current.workspaceRef === ""
      ? current.workspaces
      : [{ ref: current.workspaceRef, name: current.workspaceRef }, ...current.workspaces]
    : [];
  const wsName = options.find((w) => w.ref === current?.workspaceRef)?.name ?? current?.workspaceRef ?? "";

  return (
    <div class="runtimes">
      <header class="bar">
        <span class="wordmark">Foundry · Runtimes</span>
        {options.length > 0 && (
          <select aria-label="Workspace" value={choosing ?? current?.workspaceRef ?? ""} disabled={loading}
            onChange={(e) => {
              const ref = (e.target as HTMLSelectElement).value;
              setChoosing(ref);
              void openWorkspace(ref);
            }}>
            {options.map((w) => <option key={w.ref} value={w.ref}>{w.name}</option>)}
          </select>
        )}
        <span class="updated muted small" aria-live="polite" title={metricsError ?? undefined}>
          {updatedAt ? `updated ${clockTime(updatedAt)}` : loading ? "Loading…" : ""}
          {metricsError && " · live metrics unavailable"}
        </span>
        <button type="button" class="ghost toggle" aria-pressed={auto} onClick={() => setAuto((a) => !a)}
          title={auto ? `Stop polling live metrics every ${METRICS_POLL_MS / 1000} s` : `Poll live metrics every ${METRICS_POLL_MS / 1000} s`}>
          Auto
        </button>
        <button type="button" class="ghost" onClick={() => void openWorkspace(current?.workspaceRef ?? "")} disabled={loading} title="Refresh" aria-label="Refresh">
          <RuntimeIcon name="refresh" title="Refresh" />
        </button>
      </header>
      {current === null ? (
        <p class="muted empty">Loading Runtimes…</p>
      ) : current.workspaceRef === "" && current.workspaces.length === 0 ? (
        <p class="muted empty">No Foundry workspaces for this account.{current.reason && ` ${current.reason}`}</p>
      ) : current.workspaceRef === "" ? (
        <p class="muted empty">Choose a workspace.</p>
      ) : rows.length === 0 ? (
        <p class="muted empty">No Runtimes in {wsName}.</p>
      ) : (
        <div class="list">
          <table aria-label="Runtimes">
            <thead>
              <tr><th>Name</th><th>Type</th><th>Status</th><th>CPU</th><th>Memory</th><th><span class="muted small">Actions</span></th></tr>
            </thead>
            <tbody>
              {rows.map((rt) => (
                <Row key={rt.id} rt={rt} pending={pending[rt.id]} confirming={confirming === rt.id}
                  onStart={() => void lifecycle(rt, "start")} onStop={() => setConfirming(rt.id)}
                  onConfirm={() => void lifecycle(rt, "stop")} onCancel={() => setConfirming(null)} />
              ))}
            </tbody>
          </table>
        </div>
      )}
      {current?.truncated && <p class="muted small note">(list truncated)</p>}
      {error && (
        <div class="alert-row">
          <p role="alert" class="error">{error}</p>
          <button type="button" class="ghost" onClick={() => setError(null)}>Dismiss</button>
        </div>
      )}
    </div>
  );
}
