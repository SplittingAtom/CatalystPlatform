"use client";

import { useCallback, useEffect, useState } from "react";
import { usePolling } from "@/lib/use-polling";
import { Plug, Moon, Sun, Trash2, Plus, Cpu, FileText, X, RefreshCw, Database, Share2, User as UserIcon, Braces, Lock, Activity, Rocket, UploadCloud, Bot } from "lucide-react";
import { RuntimeMetricsModal } from "@/components/runtime-metrics-modal";
import { AgentConsoleModal } from "@/components/agent-console-modal";
import { StatusDot, EmptyState, Sparkline, useToast } from "@catalyst/ui";
import {
  connectUrl, deleteWorkload, getInjectedEnv, getWorkloadLogs,
  getWorkloadMetrics, getWorkloads, getLakeSchema, getLakeTables,
  hibernateWorkload, resumeWorkload,
  type InjectedEnvEntry, type LakeColumn,
} from "@/lib/api";
import {
  isRunning, toWorkloads, WORKLOAD_STATE_STYLE, WORKLOAD_TYPES,
  type Workload, type WorkloadType,
} from "@/lib/workload";
import { countByType, WorkloadTabs } from "@/components/workload-tabs";
import { usePersistentState } from "@/lib/use-persistent-state";
import { NewWorkloadDialog, type NewWorkloadPrefill } from "@/components/new-workload-dialog";
import { ageFrom } from "@/lib/age";
import { GitBadge } from "@/components/git-badge";
import { AppManageModal } from "@/components/app-manage-modal";

/** Publish suggests a subdomain from the Workload name. */
const slugify = (s: string) =>
  s.toLowerCase().replace(/[^a-z0-9-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40);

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
function LakeAccessModal({ workload, onClose }: { workload: Workload; onClose: () => void }) {
  const slug = (workload.container || "").toLowerCase();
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
          <span className="font-semibold">Lake access — {workload.name}</span>
          <button onClick={onClose} className="ml-auto p-1 rounded hover:bg-secondary"><X className="h-4 w-4" /></button>
        </div>
        <div className="p-4 space-y-3 text-sm">
          <p className="text-muted-foreground">
            This Workload was provisioned with <strong>user-bound Catalyst credentials</strong> as
            environment variables (values are injected into the Workload, never shown here):
          </p>
          <ul className="font-mono text-xs space-y-1">
            <li>CATALYST_API_URL <span className="text-muted-foreground">— REST API base</span></li>
            <li>CATALYST_API_KEY <span className="text-muted-foreground">— your per-Workload lake key</span></li>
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

/** Modal streaming a Workload's recent logs. */
function LogsModal({ owner, repo, workload, onClose }:
  { owner: string; repo: string; workload: Workload; onClose: () => void }) {
  const [logs, setLogs] = useState("Loading…");
  const load = useCallback(() => {
    getWorkloadLogs(owner, repo, workload.id)
      .then((r) => setLogs(r.logs || "(no output yet)"))
      .catch((e) => setLogs(`Error: ${(e as Error).message}`));
  }, [owner, repo, workload.id]);
  usePolling(load, 4000);
  return (
    <div className="fixed inset-0 z-50 bg-black/50 flex items-center justify-center p-4">
      <div className="bg-card border rounded-lg w-full max-w-3xl max-h-[85vh] flex flex-col">
        <div className="flex items-center gap-2 p-3 border-b">
          <FileText className="h-4 w-4 text-primary" />
          <span className="font-semibold">Logs — {workload.name}</span>
          <button onClick={load} title="Refresh" className="ml-auto p-1 rounded hover:bg-secondary"><RefreshCw className="h-4 w-4" /></button>
          <button onClick={onClose} className="p-1 rounded hover:bg-secondary"><X className="h-4 w-4" /></button>
        </div>
        <pre className="flex-1 overflow-auto p-3 text-xs font-mono whitespace-pre-wrap bg-background/50">{logs}</pre>
      </div>
    </div>
  );
}

/** Modal listing the env vars injected into a Workload. */
function EnvInjectedModal({ owner, repo, workload, onClose }:
  { owner: string; repo: string; workload: Workload; onClose: () => void }) {
  const [entries, setEntries] = useState<InjectedEnvEntry[] | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    setError("");
    getInjectedEnv(owner, repo, workload.id)
      .then((r) => setEntries(r.entries))
      .catch((e) => setError((e as Error).message));
  }, [owner, repo, workload.id]);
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
          <span className="font-semibold">Environment — {workload.name}</span>
          <button onClick={load} title="Refresh" className="ml-auto p-1 rounded hover:bg-secondary"><RefreshCw className="h-4 w-4" /></button>
          <button onClick={onClose} className="p-1 rounded hover:bg-secondary"><X className="h-4 w-4" /></button>
        </div>
        <div className="flex-1 overflow-auto p-3 text-sm">
          {error && <div className="rounded-md border border-status-error/40 bg-status-error/5 px-3 py-2 text-status-error">{error}</div>}
          {!error && entries === null && <p className="text-muted-foreground">Loading…</p>}
          {!error && entries !== null && entries.length === 0 && (
            <p className="text-muted-foreground">No variables were injected into this Workload.</p>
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
            Shows what was injected at this Workload&apos;s last spin-up/resume. Edits apply on the next resume.
          </p>
        </div>
      </div>
    </div>
  );
}

/** Per-workload CPU/Memory sparklines (accumulated client-side from polls). */
function WorkloadSparklines({ owner, repo, id }: { owner: string; repo: string; id: string }) {
  const [cpu, setCpu] = useState<number[]>([]);
  const [mem, setMem] = useState<number[]>([]);
  const poll = useCallback(() => {
    getWorkloadMetrics(owner, repo, id).then((m) => {
      const cpuPct = m.cpus ? (m.cpu_millicores / (m.cpus * 1000)) * 100 : m.cpu_millicores;
      const memPct = m.memory_mb ? (m.memory_mib / m.memory_mb) * 100 : m.memory_mib;
      setCpu((h) => [...h, cpuPct].slice(-24));
      setMem((h) => [...h, memPct].slice(-24));
    }).catch(() => {});
  }, [owner, repo, id]);
  // Per-workload sparkline: 10s, paused while the tab is hidden (was 5s always on).
  usePolling(poll, 10000);
  return (
    <span className="flex items-center gap-2">
      <span className="flex items-center gap-1" title="CPU"><Cpu className="h-3 w-3 text-muted-foreground" /><Sparkline data={cpu} max={100} width={56} height={16} /></span>
      <span className="flex items-center gap-1" title="Memory"><span className="text-[10px] text-muted-foreground">MEM</span><Sparkline data={mem} max={100} width={56} height={16} /></span>
    </span>
  );
}

export function WorkloadsSection({ owner, repo, onError }:
  { owner: string; repo: string; onError: (m: string) => void }) {
  const [workloads, setWorkloads] = useState<Workload[] | null>(null);
  // Non-null while the New Workload dialog is open; the value is its prefill.
  const [dialog, setDialog] = useState<NewWorkloadPrefill | null>(null);
  const [tab, setTab] = usePersistentState<WorkloadType>(
    `foundry.workloads.tab.${owner}/${repo}`, "development");
  const [consoleFor, setConsoleFor] = useState<Workload | null>(null);
  const [logsFor, setLogsFor] = useState<Workload | null>(null);
  const [lakeFor, setLakeFor] = useState<Workload | null>(null);
  const [envFor, setEnvFor] = useState<Workload | null>(null);
  const [metricsFor, setMetricsFor] = useState<Workload | null>(null);
  const [manageFor, setManageFor] = useState<Workload | null>(null);
  const toast = useToast();

  const share = async (id: string) => {
    try {
      const { url } = await connectUrl(owner, repo, id);
      await navigator.clipboard?.writeText(url);
      toast.success("Share link copied — anyone with it can open the app");
    } catch (e) { toast.error((e as Error).message); }
  };

  const load = useCallback(() => {
    getWorkloads(owner, repo).then((r) => setWorkloads(toWorkloads(r))).catch((e) => onError((e as Error).message));
  }, [owner, repo, onError]);

  useEffect(() => { load(); }, [load]);

  // Live-ish refresh while anything is transitioning (and the tab is visible).
  const transitioning = workloads?.some((w) => isRunning(w) && w.state !== "running") ?? false;
  usePolling(load, 5000, transitioning);

  const connect = (id: string) => { window.open(`/runtimes/${id}/open`, "_blank"); };

  const remove = async (inst: Workload) => {
    // Codespaces model: uncommitted work lives on the PV. Warn explicitly.
    if (!window.confirm(
      `Delete Workload "${inst.name}"?\n\nUncommitted changes on its volume will be lost. ` +
      `Commit and push first if you want to keep them.`)) return;
    try { await deleteWorkload(owner, repo, inst.id); toast.success("Workload deleted"); load(); }
    catch (e) { const m = (e as Error).message; onError(m); toast.error(m); }
  };

  const act = async (fn: Promise<unknown>) => {
    try { await fn; load(); } catch (e) { onError((e as Error).message); }
  };

  // Grouped client-side from the list already fetched — no per-tab request.
  const counts = countByType(workloads ?? []);
  const shown = (workloads ?? []).filter((w) => w.type === tab);
  const typeCard = WORKLOAD_TYPES.find((t) => t.id === tab)!;

  return (
    <div className="glow-hover rounded-lg border bg-card p-4">
      <div className="flex items-center justify-between mb-3">
        <h2 className="text-lg font-semibold flex items-center gap-2">
          <Cpu className="h-5 w-5 text-primary" /> Workloads
        </h2>
        <button onClick={() => setDialog({ type: tab })}
          className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90">
          <Plus className="h-4 w-4" /> New Workload
        </button>
      </div>

      <WorkloadTabs counts={counts} active={tab} onChange={setTab} />

      <div className="pt-3">
        {workloads === null ? (
          <p className="text-sm text-muted-foreground">Loading Workloads…</p>
        ) : shown.length === 0 ? (
          <EmptyState icon={<Cpu />} title={`No ${typeCard.label} Workloads`}
            description={typeCard.blurb}
            action={
              <button onClick={() => setDialog({ type: tab })}
                className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90">
                <Plus className="h-4 w-4" /> New Workload
              </button>
            } />
        ) : (
          <ul className="space-y-2">
            {shown.map((i) => (
              <li key={i.id} className="flex items-center gap-3 rounded-md border px-3 py-2 text-sm">
                <StatusDot status={WORKLOAD_STATE_STYLE[i.state].tone} pulse={WORKLOAD_STATE_STYLE[i.state].pulse} />
                <span className="font-medium">{i.name}</span>
                {i.type === "application" && (
                  <span className="text-[10px] uppercase tracking-wide rounded-full border border-primary/40 text-primary px-1.5 py-0.5" title="Application Workload">app</span>
                )}
                {i.type === "agent" && (
                  <span className="text-[10px] uppercase tracking-wide rounded-full border border-primary/40 text-primary px-1.5 py-0.5" title="Agent Workload (headless)">agent</span>
                )}
                <span className="text-xs text-muted-foreground">{i.status}</span>
                <span className="text-xs text-muted-foreground">{i.container}</span>
                {i.type === "application" && i.subdomain && (
                  <a href={`https://${i.subdomain}.app.foundry.atom.splittingatom.io`} target="_blank" rel="noreferrer"
                    className="text-xs text-primary hover:underline font-mono" title="Open app">
                    {i.subdomain}.app.foundry…
                  </a>
                )}
                {i.type === "application" && i.accessTier && (
                  <span className="text-[10px] rounded-full border px-1.5 py-0.5 text-muted-foreground" title="Access tier">{i.accessTier}</span>
                )}
                {(i.cpus || i.memoryMb) && (
                  <span className="text-xs text-muted-foreground">
                    {i.cpus} vCPU · {i.memoryMb ? Math.round(i.memoryMb / 1024) : "?"} GiB
                  </span>
                )}
                {i.packageName && <span className="text-xs text-muted-foreground border rounded-full px-2 py-0.5" title="Package bundle">{i.packageName}</span>}
                {i.status === "stopped" && i.statusMessage?.includes("idle") && (
                  <span className="text-xs text-amber-500 border border-amber-500/40 rounded px-1.5" title={i.statusMessage}>auto-hibernated</span>
                )}
                {i.createdAt && <span className="text-xs text-muted-foreground" title={i.createdAt}>· up {ageFrom(i.createdAt)}</span>}
                {i.mine === false && (
                  <span className="flex items-center gap-1 text-xs text-muted-foreground border rounded-full px-2 py-0.5"
                    title="Provisioned by another member">
                    <UserIcon className="h-3 w-3" /> {i.ownerName || "teammate"}
                  </span>
                )}
                {i.status === "ready" && i.mine !== false && <GitBadge id={i.id} />}
                {i.status === "ready" && <WorkloadSparklines owner={owner} repo={repo} id={i.id} />}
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
                          onClick={() => setDialog({ type: "application", subdomain: slugify(i.name || "app") })}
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
                        <button onClick={() => act(hibernateWorkload(owner, repo, i.id))} title="Hibernate"
                          className="p-1.5 rounded hover:bg-secondary"><Moon className="h-4 w-4" /></button>
                      )}
                      {i.status === "stopped" && (
                        <button onClick={() => act(resumeWorkload(owner, repo, i.id))} title="Resume"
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
      {logsFor && <LogsModal owner={owner} repo={repo} workload={logsFor} onClose={() => setLogsFor(null)} />}
      {lakeFor && <LakeAccessModal workload={lakeFor} onClose={() => setLakeFor(null)} />}
      {envFor && <EnvInjectedModal owner={owner} repo={repo} workload={envFor} onClose={() => setEnvFor(null)} />}
      {metricsFor && <RuntimeMetricsModal workload={metricsFor} onClose={() => setMetricsFor(null)} />}
      {manageFor && <AppManageModal workload={manageFor} onClose={() => setManageFor(null)} onError={onError} />}
      {consoleFor && <AgentConsoleModal workload={consoleFor} onClose={() => setConsoleFor(null)} onError={onError} />}
      {dialog && (
        <NewWorkloadDialog owner={owner} repo={repo} prefill={dialog}
          existingNames={(workloads ?? []).map((w) => w.name)}
          onClose={() => setDialog(null)} onProvisioned={load} />
      )}
    </div>
  );
}
