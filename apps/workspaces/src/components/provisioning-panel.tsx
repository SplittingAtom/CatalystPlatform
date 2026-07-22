"use client";

import { useCallback, useEffect, useState } from "react";
import { Plug, Moon, Sun, Trash2, Plus, Cpu, FileText, X, RefreshCw, Database, Share2, User as UserIcon, Braces, Lock, Activity, Rocket, UploadCloud, Bot } from "lucide-react";
import { RuntimeMetricsModal } from "@/components/runtime-metrics-modal";
import { AgentConsoleModal } from "@/components/agent-console-modal";
import { StatusDot, EmptyState, Sparkline, useToast } from "@catalyst/ui";
import type { StatusDotStatus } from "@catalyst/ui";
import {
  connectUrl, deleteInstance, getAdminContainers, getContainers, getInjectedEnv, getInstanceLogs,
  getInstanceMetrics, getInstances, getLakeSchema, getLakeTables, getPackages,
  hibernateInstance, provisionInstance, resumeInstance,
  type Container, type Instance, type InjectedEnvEntry, type LakeColumn, type Package,
  type RuntimeType, type AccessTier,
} from "@/lib/api";
import { ageFrom } from "@/lib/age";
import { GitBadge } from "@/components/git-badge";
import { AppManageModal } from "@/components/app-manage-modal";

const RUNNING = new Set(["ready", "starting", "provisioning", "pending"]);

// Foundry Runtime types (spec 1f94d8b3). Only Development is provisionable in
// v1; Application/Agent are shown but disabled until their releases.
const RUNTIME_TYPES: {
  id: RuntimeType; label: string; available: boolean; blurb: string;
}[] = [
  { id: "development", label: "Development", available: true,
    blurb: "Interactive dev environments — notebooks, editors, agents." },
  { id: "application", label: "Application", available: true,
    blurb: "Deploy a repo (or third-party app) served at its own subdomain." },
  { id: "agent", label: "Agent", available: true,
    blurb: "Headless invokable services — call them via the platform." },
];

const supportsType = (c: Container, t: RuntimeType) =>
  (c.supported_types ?? ["development"]).includes(t);
function dot(status: string): StatusDotStatus {
  if (status === "ready") return "success";
  if (status === "error") return "error";
  if (status === "stopped") return "neutral";
  return "warning";
}

/** Searchable lake table list; clicking a table reveals its real columns. */
function LakeBrowser() {
  const [tables, setTables] = useState<string[] | null>(null);
  const [filter, setFilter] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [cols, setCols] = useState<LakeColumn[] | null>(null);
  const toast = useToast();

  useEffect(() => {
    getLakeTables().then((r) => setTables(r.tables)).catch(() => setTables([]));
  }, []);

  const open = (t: string) => {
    setSelected(t);
    setCols(null);
    const idx = t.lastIndexOf(".");
    getLakeSchema(t.slice(0, idx), t.slice(idx + 1))
      .then((r) => setCols(r.columns))
      .catch((e) => { setCols([]); toast.error((e as Error).message); });
  };

  const shown = (tables ?? []).filter((t) => t.toLowerCase().includes(filter.toLowerCase())).slice(0, 50);
  return (
    <div>
      <div className="flex items-center justify-between mb-1">
        <span className="text-xs uppercase tracking-wide text-muted-foreground">Browse the lake</span>
        {selected && cols && cols.length > 0 && (
          <button className="text-xs text-primary hover:underline"
            onClick={() => navigator.clipboard?.writeText(cols.map((c) => c.name).join(", "))}>
            Copy columns
          </button>
        )}
      </div>
      <input value={filter} onChange={(e) => { setFilter(e.target.value); }}
        placeholder={tables === null ? "Loading tables…" : `Filter ${tables.length} tables…`}
        className="w-full rounded-md border bg-background px-2 py-1 text-xs mb-1" />
      <div className="max-h-40 overflow-auto rounded border bg-background/60 text-xs font-mono">
        {shown.map((t) => (
          <div key={t}>
            <button onClick={() => open(t)}
              className={`w-full text-left px-2 py-0.5 hover:bg-secondary ${selected === t ? "text-primary" : ""}`}>
              {t}
            </button>
            {selected === t && (
              <div className="px-4 pb-1 text-muted-foreground">
                {cols === null ? "loading…" : cols.length === 0 ? "(no columns returned)"
                  : cols.map((c) => `${c.name}:${c.type}`).join("  ")}
              </div>
            )}
          </div>
        ))}
        {tables !== null && shown.length === 0 && <p className="px-2 py-1 text-muted-foreground">no match</p>}
      </div>
    </div>
  );
}

/** Modal showing the container's injected lake credentials + a starter
 * snippet matched to the runtime. Env var VALUES are never displayed. */
function LakeAccessModal({ instance, onClose }: { instance: Instance; onClose: () => void }) {
  const slug = (instance.container || "").toLowerCase();
  const python = `import catalyst_lake\n\nres = catalyst_lake.sql("""\n  SELECT player_id, SUM(hr) AS hr\n  FROM mlb.lahman.batting\n  GROUP BY player_id ORDER BY hr DESC LIMIT 10\n""")\nprint(res["data"])  # or catalyst_lake.df(...) with pandas`;
  const n8n = `HTTP Request node:\n  URL:    {{ $env.CATALYST_API_URL }}/query/sql\n  Header: X-API-Key = {{ $env.CATALYST_API_KEY }}\n  Body:   {"sql": "SELECT ... FROM catalog.namespace.table"}\n(or pick the preloaded "Catalyst API" credential)`;
  const shell = `curl -s -X POST "$CATALYST_API_URL/query/sql" \\\n  -H "X-API-Key: $CATALYST_API_KEY" \\\n  -H "Content-Type: application/json" \\\n  -d '{"sql": "SELECT 1"}'`;
  const snippet = slug.includes("n8n") ? n8n
    : (slug.includes("jupyter") || slug.includes("marimo")) ? python : shell;
  const copy = () => { navigator.clipboard?.writeText(snippet); };
  return (
    <div className="fixed inset-0 z-50 bg-black/50 flex items-center justify-center p-4">
      <div className="bg-card border rounded-lg w-full max-w-xl">
        <div className="flex items-center gap-2 p-3 border-b">
          <Database className="h-4 w-4 text-primary" />
          <span className="font-semibold">Lake access — {instance.name}</span>
          <button onClick={onClose} className="ml-auto p-1 rounded hover:bg-secondary"><X className="h-4 w-4" /></button>
        </div>
        <div className="p-4 space-y-3 text-sm">
          <p className="text-muted-foreground">
            This Runtime was provisioned with <strong>user-bound Catalyst credentials</strong> as
            environment variables (values are injected into the Runtime, never shown here):
          </p>
          <ul className="font-mono text-xs space-y-1">
            <li>CATALYST_API_URL <span className="text-muted-foreground">— REST API base</span></li>
            <li>CATALYST_API_KEY <span className="text-muted-foreground">— your per-Runtime lake key</span></li>
            <li>CATALYST_ICEBERG_URI <span className="text-muted-foreground">— Iceberg REST catalog</span></li>
          </ul>
          <div>
            <div className="flex items-center justify-between mb-1">
              <span className="text-xs uppercase tracking-wide text-muted-foreground">Starter snippet ({slug || "shell"})</span>
              <button onClick={copy} className="text-xs text-primary hover:underline">Copy</button>
            </div>
            <pre className="rounded border bg-background/60 p-3 text-xs overflow-auto whitespace-pre-wrap">{snippet}</pre>
          </div>
          <LakeBrowser />
          <p className="text-xs text-muted-foreground">
            Tables use <code>catalog.namespace.table</code> notation; columns are snake_case
            (ingestion may rename them — check the browser above).
          </p>
        </div>
      </div>
    </div>
  );
}

/** Modal streaming a Runtime's recent logs. */
function LogsModal({ owner, repo, instance, onClose }:
  { owner: string; repo: string; instance: Instance; onClose: () => void }) {
  const [logs, setLogs] = useState("Loading…");
  const load = useCallback(() => {
    getInstanceLogs(owner, repo, instance.id)
      .then((r) => setLogs(r.logs || "(no output yet)"))
      .catch((e) => setLogs(`Error: ${(e as Error).message}`));
  }, [owner, repo, instance.id]);
  useEffect(() => {
    load();
    const t = setInterval(load, 4000);
    return () => clearInterval(t);
  }, [load]);
  return (
    <div className="fixed inset-0 z-50 bg-black/50 flex items-center justify-center p-4">
      <div className="bg-card border rounded-lg w-full max-w-3xl max-h-[85vh] flex flex-col">
        <div className="flex items-center gap-2 p-3 border-b">
          <FileText className="h-4 w-4 text-primary" />
          <span className="font-semibold">Logs — {instance.name}</span>
          <button onClick={load} title="Refresh" className="ml-auto p-1 rounded hover:bg-secondary"><RefreshCw className="h-4 w-4" /></button>
          <button onClick={onClose} className="p-1 rounded hover:bg-secondary"><X className="h-4 w-4" /></button>
        </div>
        <pre className="flex-1 overflow-auto p-3 text-xs font-mono whitespace-pre-wrap bg-background/50">{logs}</pre>
      </div>
    </div>
  );
}

/** Modal listing the env vars injected into a Runtime. */
function EnvInjectedModal({ owner, repo, instance, onClose }:
  { owner: string; repo: string; instance: Instance; onClose: () => void }) {
  const [entries, setEntries] = useState<InjectedEnvEntry[] | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    setError("");
    getInjectedEnv(owner, repo, instance.id)
      .then((r) => setEntries(r.entries))
      .catch((e) => setError((e as Error).message));
  }, [owner, repo, instance.id]);
  useEffect(() => { load(); }, [load]);

  const groups: { type: InjectedEnvEntry["type"]; label: string; hint: string }[] = [
    { type: "plain", label: "Variables", hint: "plain admin values" },
    { type: "secret", label: "Secrets", hint: "values hidden" },
    { type: "system", label: "System", hint: "platform-injected, values hidden" },
  ];

  return (
    <div className="fixed inset-0 z-50 bg-black/50 flex items-center justify-center p-4">
      <div className="bg-card border rounded-lg w-full max-w-2xl max-h-[85vh] flex flex-col">
        <div className="flex items-center gap-2 p-3 border-b">
          <Braces className="h-4 w-4 text-primary" />
          <span className="font-semibold">Environment — {instance.name}</span>
          <button onClick={load} title="Refresh" className="ml-auto p-1 rounded hover:bg-secondary"><RefreshCw className="h-4 w-4" /></button>
          <button onClick={onClose} className="p-1 rounded hover:bg-secondary"><X className="h-4 w-4" /></button>
        </div>
        <div className="flex-1 overflow-auto p-3 text-sm">
          {error && <div className="rounded-md border border-status-error/40 bg-status-error/5 px-3 py-2 text-status-error">{error}</div>}
          {!error && entries === null && <p className="text-muted-foreground">Loading…</p>}
          {!error && entries !== null && entries.length === 0 && (
            <p className="text-muted-foreground">No variables were injected into this Runtime.</p>
          )}
          {!error && entries && entries.length > 0 && groups.map((g) => {
            const rows = entries.filter((e) => e.type === g.type);
            if (rows.length === 0) return null;
            return (
              <div key={g.type} className="mb-4">
                <div className="flex items-center gap-2 mb-1 text-xs uppercase tracking-wide text-muted-foreground">
                  {g.label} <span className="normal-case">· {g.hint}</span>
                </div>
                <ul className="divide-y border rounded-md">
                  {rows.map((e) => (
                    <li key={`${e.type}:${e.key}`} className="flex items-center gap-3 px-3 py-1.5 font-mono text-xs">
                      <span className="font-medium text-primary shrink-0">{e.key}</span>
                      <span className="ml-auto text-muted-foreground truncate">
                        {e.type === "plain"
                          ? e.value
                          : <span className="inline-flex items-center gap-1"><Lock className="h-3 w-3" /> ••••••</span>}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            );
          })}
          <p className="text-xs text-muted-foreground mt-2">
            Shows what was injected at this Runtime&apos;s last spin-up/resume. Edits apply on the next resume.
          </p>
        </div>
      </div>
    </div>
  );
}

/** Per-instance CPU/Memory sparklines (accumulated client-side from polls). */
function InstanceSparklines({ owner, repo, id }: { owner: string; repo: string; id: string }) {
  const [cpu, setCpu] = useState<number[]>([]);
  const [mem, setMem] = useState<number[]>([]);
  useEffect(() => {
    let active = true;
    const poll = () => getInstanceMetrics(owner, repo, id).then((m) => {
      if (!active) return;
      const cpuPct = m.cpus ? (m.cpu_millicores / (m.cpus * 1000)) * 100 : m.cpu_millicores;
      const memPct = m.memory_mb ? (m.memory_mib / m.memory_mb) * 100 : m.memory_mib;
      setCpu((h) => [...h, cpuPct].slice(-24));
      setMem((h) => [...h, memPct].slice(-24));
    }).catch(() => {});
    poll();
    const t = setInterval(poll, 5000);
    return () => { active = false; clearInterval(t); };
  }, [owner, repo, id]);
  return (
    <span className="flex items-center gap-2">
      <span className="flex items-center gap-1" title="CPU"><Cpu className="h-3 w-3 text-muted-foreground" /><Sparkline data={cpu} max={100} width={56} height={16} /></span>
      <span className="flex items-center gap-1" title="Memory"><span className="text-[10px] text-muted-foreground">MEM</span><Sparkline data={mem} max={100} width={56} height={16} /></span>
    </span>
  );
}

export function ProvisioningPanel({ owner, repo, onError }:
  { owner: string; repo: string; onError: (m: string) => void }) {
  const [containers, setContainers] = useState<Container[]>([]);
  const [instances, setInstances] = useState<Instance[] | null>(null);
  const [rtype, setRtype] = useState<RuntimeType>("development");
  const [containerId, setContainerId] = useState("");
  const [runtimeStatus, setRuntimeStatus] = useState<Record<string, string>>({});
  const [packages, setPackages] = useState<Package[]>([]);
  const [packageId, setPackageId] = useState("");
  const [storageGb, setStorageGb] = useState(5);
  const [cpus, setCpus] = useState(1);
  const [memoryMb, setMemoryMb] = useState(2048);
  const [busy, setBusy] = useState(false);
  const [subdomain, setSubdomain] = useState("");
  const [accessTier, setAccessTier] = useState<AccessTier>("workspace");
  const [alwaysOn, setAlwaysOn] = useState(false);
  const [tokenQuota, setTokenQuota] = useState("");
  const [consoleFor, setConsoleFor] = useState<Instance | null>(null);
  const [logsFor, setLogsFor] = useState<Instance | null>(null);
  const [lakeFor, setLakeFor] = useState<Instance | null>(null);
  const [envFor, setEnvFor] = useState<Instance | null>(null);
  const [metricsFor, setMetricsFor] = useState<Instance | null>(null);
  const [manageFor, setManageFor] = useState<Instance | null>(null);
  const toast = useToast();

  const share = async (id: string) => {
    try {
      const { url } = await connectUrl(owner, repo, id);
      await navigator.clipboard?.writeText(url);
      toast.success("Share link copied — anyone with it can open the app");
    } catch (e) { toast.error((e as Error).message); }
  };

  const load = useCallback(() => {
    getInstances(owner, repo).then(setInstances).catch((e) => onError((e as Error).message));
  }, [owner, repo, onError]);

  useEffect(() => {
    getAdminContainers().then((rows) =>
      setRuntimeStatus(Object.fromEntries(rows.map((r) => [r.id, r.status])))).catch(() => {});
    getPackages().then(setPackages).catch(() => {});
    getContainers().then(setContainers)
      .catch((e) => onError((e as Error).message));
    load();
  }, [load, onError]);

  // Containers available for the selected type. Keep the selection valid when
  // the type (or the fetched list) changes.
  const visibleContainers = containers.filter((c) => supportsType(c, rtype));
  useEffect(() => {
    if (!visibleContainers.some((c) => c.id === containerId)) {
      setContainerId(visibleContainers[0]?.id ?? "");
    }
  }, [rtype, containers]); // eslint-disable-line react-hooks/exhaustive-deps

  // Live-ish refresh while anything is transitioning.
  useEffect(() => {
    const transitioning = instances?.some((i) => RUNNING.has(i.status) && i.status !== "ready");
    if (!transitioning) return;
    const id = setInterval(load, 5000);
    return () => clearInterval(id);
  }, [instances, load]);

  const isApp = rtype === "application";
  const isAgent = rtype === "agent";
  const provision = async () => {
    if (!containerId) return;
    if (isApp && !subdomain.trim()) { onError("Applications need a subdomain."); return; }
    setBusy(true);
    try {
      await provisionInstance(owner, repo, {
        container_id: containerId, type: rtype, storage_gb: storageGb, cpus, memory_mb: memoryMb,
        ...(packageId ? { package_id: packageId } : {}),
        ...(isApp ? { subdomain: subdomain.trim().toLowerCase(), access_tier: accessTier } : {}),
        ...(isAgent ? {
          always_on: alwaysOn,
          ...(tokenQuota.trim() ? { token_quota_monthly: Number(tokenQuota) } : {}),
        } : {}),
      });
      toast.success(isAgent ? "Agent provisioning started" : isApp ? "App provisioning started" : "Provisioning started");
      setSubdomain("");
      load();
    } catch (e) { const m = (e as Error).message; onError(m); toast.error(m); } finally { setBusy(false); }
  };

  const connect = (id: string) => { window.open(`/runtimes/${id}/open`, "_blank"); };

  const remove = async (inst: Instance) => {
    // Codespaces model: uncommitted work lives on the PV. Warn explicitly.
    if (!window.confirm(
      `Delete Runtime "${inst.name}"?\n\nUncommitted changes on its volume will be lost. ` +
      `Commit and push first if you want to keep them.`)) return;
    try { await deleteInstance(owner, repo, inst.id); toast.success("Runtime deleted"); load(); }
    catch (e) { const m = (e as Error).message; onError(m); toast.error(m); }
  };

  const act = async (fn: Promise<unknown>) => {
    try { await fn; load(); } catch (e) { onError((e as Error).message); }
  };

  return (
    <div className="glow-hover rounded-lg border bg-card p-4">
      <h2 className="text-lg font-semibold mb-3 flex items-center gap-2">
        <Cpu className="h-5 w-5 text-primary" /> Runtimes
      </h2>

      {/* Step 1 — pick a Runtime type. Only Development is selectable in v1. */}
      <div className="mb-3">
        <span className="block text-sm text-muted-foreground mb-1.5">Runtime type</span>
        <div className="flex flex-wrap gap-2">
          {RUNTIME_TYPES.map((t) => (
            <button key={t.id} type="button" disabled={!t.available}
              onClick={() => t.available && setRtype(t.id)}
              title={t.blurb}
              aria-pressed={rtype === t.id}
              className={
                "rounded-md border px-3 py-1.5 text-sm text-left transition " +
                (rtype === t.id
                  ? "border-primary bg-primary/10 text-foreground"
                  : t.available
                    ? "bg-background hover:bg-secondary"
                    : "bg-background opacity-50 cursor-not-allowed")
              }>
              <span className="font-medium">{t.label}</span>
              {!t.available && (
                <span className="ml-1.5 text-[10px] uppercase tracking-wide text-muted-foreground">
                  {t.id === "application" ? "v1.3" : "v1.4"}
                </span>
              )}
              <span className="block text-xs text-muted-foreground">{t.blurb}</span>
            </button>
          ))}
        </div>
      </div>

      {/* Step 2 — pick a Container that supports the selected type. */}
      <div className="flex flex-wrap items-end gap-3 pb-4 border-b">
        <label className="text-sm">
          <span className="block text-muted-foreground mb-1">Container</span>
          <div className="flex items-center gap-2">
            <select value={containerId} onChange={(e) => setContainerId(e.target.value)}
              disabled={visibleContainers.length === 0}
              className="rounded-md border bg-background px-3 py-1.5 text-sm min-w-48 disabled:opacity-50">
              {visibleContainers.length === 0 && <option value="">No Containers for this type</option>}
              {visibleContainers.map((c) => {
                const s = runtimeStatus[c.id];
                return <option key={c.id} value={c.id}>{c.name}{s && s !== "ready" ? ` — ${s}` : ""}</option>;
              })}
            </select>
            {containerId && runtimeStatus[containerId] && (
              <span className="flex items-center gap-1 text-xs text-muted-foreground" title="Runtime status">
                <StatusDot status={runtimeStatus[containerId] === "ready" ? "success"
                  : runtimeStatus[containerId] === "error" ? "error" : "warning"} />
                {runtimeStatus[containerId]}
              </span>
            )}
          </div>
        </label>
        <label className="text-sm">
          <span className="block text-muted-foreground mb-1">CPU (vCPU)</span>
          <select value={cpus} onChange={(e) => setCpus(Number(e.target.value))}
            className="rounded-md border bg-background px-3 py-1.5 text-sm w-24">
            {[0.5, 1, 2, 4, 8].map((v) => <option key={v} value={v}>{v}</option>)}
          </select>
        </label>
        <label className="text-sm">
          <span className="block text-muted-foreground mb-1">RAM</span>
          <select value={memoryMb} onChange={(e) => setMemoryMb(Number(e.target.value))}
            className="rounded-md border bg-background px-3 py-1.5 text-sm w-28">
            {[[1024, "1 GiB"], [2048, "2 GiB"], [4096, "4 GiB"], [8192, "8 GiB"], [16384, "16 GiB"]].map(
              ([v, label]) => <option key={v} value={v}>{label}</option>)}
          </select>
        </label>
        <label className="text-sm">
          <span className="block text-muted-foreground mb-1">Packages</span>
          <select value={packageId} onChange={(e) => setPackageId(e.target.value)}
            className="rounded-md border bg-background px-3 py-1.5 text-sm w-36">
            <option value="">none</option>
            {packages.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        </label>
        <label className="text-sm">
          <span className="block text-muted-foreground mb-1">Volume (GiB)</span>
          <input type="number" min={1} max={100} value={storageGb}
            onChange={(e) => setStorageGb(Number(e.target.value))}
            className="rounded-md border bg-background px-3 py-1.5 text-sm w-24" />
        </label>
        {isApp && (
          <>
            <label className="text-sm">
              <span className="block text-muted-foreground mb-1">Subdomain</span>
              <input value={subdomain} placeholder="myapp"
                onChange={(e) => setSubdomain(e.target.value)}
                className="rounded-md border bg-background px-3 py-1.5 text-sm w-36 font-mono" />
            </label>
            <label className="text-sm">
              <span className="block text-muted-foreground mb-1">Access</span>
              <select value={accessTier} onChange={(e) => setAccessTier(e.target.value as AccessTier)}
                className="rounded-md border bg-background px-3 py-1.5 text-sm w-36">
                <option value="private">Private (owner)</option>
                <option value="workspace">Workspace</option>
                <option value="authenticated">Authenticated</option>
                <option value="public">Public</option>
              </select>
            </label>
          </>
        )}
        {isAgent && (
          <>
            <label className="text-sm">
              <span className="block text-muted-foreground mb-1">Token quota / mo</span>
              <input type="number" min={0} value={tokenQuota} placeholder="off"
                onChange={(e) => setTokenQuota(e.target.value)}
                className="rounded-md border bg-background px-3 py-1.5 text-sm w-28" />
            </label>
            <label className="text-sm flex items-center gap-1.5 mt-5">
              <input type="checkbox" checked={alwaysOn} onChange={(e) => setAlwaysOn(e.target.checked)} />
              <span className="text-muted-foreground">Always-on</span>
            </label>
          </>
        )}
        <button onClick={provision} disabled={busy || !containerId}
          className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90 disabled:opacity-50">
          <Plus className="h-4 w-4" /> {busy ? "Provisioning…" : "Provision"}
        </button>
      </div>

      <div className="pt-3">
        {instances === null ? (
          <p className="text-sm text-muted-foreground">Loading Runtimes…</p>
        ) : instances.length === 0 ? (
          <EmptyState icon={<Cpu />} title="No Runtimes"
            description="Provision one above to start working in this Project." />
        ) : (
          <ul className="space-y-2">
            {instances.map((i) => (
              <li key={i.id} className="flex items-center gap-3 rounded-md border px-3 py-2 text-sm">
                <StatusDot status={dot(i.status)} pulse={RUNNING.has(i.status) && i.status !== "ready"} />
                <span className="font-medium">{i.name}</span>
                {i.type === "application" && (
                  <span className="text-[10px] uppercase tracking-wide rounded-full border border-primary/40 text-primary px-1.5 py-0.5" title="Application Runtime">app</span>
                )}
                {i.type === "agent" && (
                  <span className="text-[10px] uppercase tracking-wide rounded-full border border-primary/40 text-primary px-1.5 py-0.5" title="Agent Runtime (headless)">agent</span>
                )}
                <span className="text-xs text-muted-foreground">{i.status}</span>
                <span className="text-xs text-muted-foreground">{i.container}</span>
                {i.type === "application" && i.subdomain && (
                  <a href={`https://${i.subdomain}.app.foundry.atom.splittingatom.io`} target="_blank" rel="noreferrer"
                    className="text-xs text-primary hover:underline font-mono" title="Open app">
                    {i.subdomain}.app.foundry…
                  </a>
                )}
                {i.type === "application" && i.access_tier && (
                  <span className="text-[10px] rounded-full border px-1.5 py-0.5 text-muted-foreground" title="Access tier">{i.access_tier}</span>
                )}
                {(i.cpus || i.memory_mb) && (
                  <span className="text-xs text-muted-foreground">
                    {i.cpus} vCPU · {i.memory_mb ? Math.round(i.memory_mb / 1024) : "?"} GiB
                  </span>
                )}
                {i.package && <span className="text-xs text-muted-foreground border rounded-full px-2 py-0.5" title="Package bundle">{i.package}</span>}
                {i.status === "stopped" && i.status_message?.includes("idle") && (
                  <span className="text-xs text-amber-500 border border-amber-500/40 rounded px-1.5" title={i.status_message}>auto-hibernated</span>
                )}
                {i.created_at && <span className="text-xs text-muted-foreground" title={i.created_at}>· up {ageFrom(i.created_at)}</span>}
                {i.mine === false && (
                  <span className="flex items-center gap-1 text-xs text-muted-foreground border rounded-full px-2 py-0.5"
                    title="Provisioned by another member">
                    <UserIcon className="h-3 w-3" /> {i.owner_name || "teammate"}
                  </span>
                )}
                {i.status === "ready" && i.mine !== false && <GitBadge id={i.id} />}
                {i.status === "ready" && <InstanceSparklines owner={owner} repo={repo} id={i.id} />}
                <div className="ml-auto flex items-center gap-1">
                  <button onClick={() => setLakeFor(i)} title="Lake access"
                    className="p-1.5 rounded hover:bg-secondary"><Database className="h-4 w-4" /></button>
                  {i.mine !== false && (
                    <>
                      {i.type === "application" && (
                        <button onClick={() => setManageFor(i)} title="Manage app (health · deploy · rollback)"
                          className="p-1.5 rounded hover:bg-secondary"><Rocket className="h-4 w-4" /></button>
                      )}
                      {i.type === "agent" && (
                        <button onClick={() => setConsoleFor(i)} title="Agent console (invoke · runs · budget)"
                          className="p-1.5 rounded hover:bg-secondary"><Bot className="h-4 w-4" /></button>
                      )}
                      {i.type !== "application" && i.status === "ready" && (
                        <button title="Publish as an Application"
                          onClick={() => { setRtype("application"); setSubdomain((i.name || "app").toLowerCase().replace(/[^a-z0-9-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40)); window.scrollTo({ top: 0, behavior: "smooth" }); toast.success("Publish: pick an app Container + subdomain above, then Provision"); }}
                          className="p-1.5 rounded hover:bg-secondary"><UploadCloud className="h-4 w-4" /></button>
                      )}
                      <button onClick={() => setLogsFor(i)} title="Logs"
                        className="p-1.5 rounded hover:bg-secondary"><FileText className="h-4 w-4" /></button>
                      {i.status === "ready" && (
                        <button onClick={() => setMetricsFor(i)} title="Metrics"
                          className="p-1.5 rounded hover:bg-secondary"><Activity className="h-4 w-4" /></button>
                      )}
                      {i.status === "ready" && (
                        <button onClick={() => setEnvFor(i)} title="Environment variables"
                          className="p-1.5 rounded hover:bg-secondary"><Braces className="h-4 w-4" /></button>
                      )}
                      {i.status === "ready" && (
                        <button onClick={() => share(i.id)} title="Copy share link"
                          className="p-1.5 rounded hover:bg-secondary"><Share2 className="h-4 w-4" /></button>
                      )}
                      {i.status === "ready" && (
                        <button onClick={() => connect(i.id)} title="Connect"
                          className="p-1.5 rounded hover:bg-secondary"><Plug className="h-4 w-4" /></button>
                      )}
                      {i.status === "ready" && (
                        <button onClick={() => act(hibernateInstance(owner, repo, i.id))} title="Hibernate"
                          className="p-1.5 rounded hover:bg-secondary"><Moon className="h-4 w-4" /></button>
                      )}
                      {i.status === "stopped" && (
                        <button onClick={() => act(resumeInstance(owner, repo, i.id))} title="Resume"
                          className="p-1.5 rounded hover:bg-secondary"><Sun className="h-4 w-4" /></button>
                      )}
                      <button onClick={() => remove(i)} title="Delete"
                        className="p-1.5 rounded hover:bg-secondary text-status-error"><Trash2 className="h-4 w-4" /></button>
                    </>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>
      {logsFor && <LogsModal owner={owner} repo={repo} instance={logsFor} onClose={() => setLogsFor(null)} />}
      {lakeFor && <LakeAccessModal instance={lakeFor} onClose={() => setLakeFor(null)} />}
      {envFor && <EnvInjectedModal owner={owner} repo={repo} instance={envFor} onClose={() => setEnvFor(null)} />}
      {metricsFor && <RuntimeMetricsModal instance={metricsFor} onClose={() => setMetricsFor(null)} />}
      {manageFor && <AppManageModal instance={manageFor} onClose={() => setManageFor(null)} onError={onError} />}
      {consoleFor && <AgentConsoleModal instance={consoleFor} onClose={() => setConsoleFor(null)} onError={onError} />}
    </div>
  );
}
