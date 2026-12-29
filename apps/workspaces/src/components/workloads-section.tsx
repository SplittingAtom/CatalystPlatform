"use client";

import { useCallback, useEffect, useState } from "react";
import { usePolling } from "@/lib/use-polling";
import { Plus, Cpu, FileText, X, RefreshCw, Database, Braces, Lock } from "lucide-react";
import { RuntimeMetricsModal } from "@/components/runtime-metrics-modal";
import { AgentConsoleModal } from "@/components/agent-console-modal";
import { DIALOG_OVERLAY, DIALOG_SURFACE, cn, Card, CardAction, CardContent, CardHeader, CardTitle, EmptyState, useConfirm, useToast } from "@catalyst/ui";
import {
  connectUrl, deleteWorkload, getContainers, getInjectedEnv, getServedModels,
  getWorkloadQuota, getWorkloads, getLakeSchema, getLakeTables,
  hibernateWorkload, pauseWorkload, resumeWorkload, unpauseWorkload, wlGit,
  type InjectedEnvEntry, type LakeColumn, type ServedModel, type WorkloadQuota,
} from "@/lib/api";
import { isTransitioning } from "@/lib/serving";
import { ModelsGrid } from "@/components/serving/models-grid";
import { DeployModelDialog } from "@/components/deploy-model-dialog";
import { LogViewerModal } from "@/components/log-viewer-modal";
import {
  isRunning, toWorkloads, WORKLOAD_TYPES, type Workload, type WorkloadType,
} from "@/lib/workload";
import { countByType, WorkloadTabs } from "@/components/workload-tabs";
import { WorkloadTile, type WorkloadActions } from "@/components/workload-tile";
import { StarToggle } from "@/components/star-toggle";
import { useProjectMetrics } from "@/lib/project-metrics";
import { usePersistentState } from "@/lib/use-persistent-state";
import { NewWorkloadDialog, type NewWorkloadPrefill } from "@/components/new-workload-dialog";
import { AppManageModal } from "@/components/app-manage-modal";
import { WorkloadTerminalModal } from "@/components/workload-terminal-modal";
import { SshConnectModal } from "@/components/ssh-connect-modal";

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
    <div className={cn(DIALOG_OVERLAY, "flex items-center justify-center p-4")}>
      <div className={cn(DIALOG_SURFACE, "w-full max-w-xl")}>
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
    <div className={cn(DIALOG_OVERLAY, "flex items-center justify-center p-4")}>
      <div className={cn(DIALOG_SURFACE, "w-full max-w-2xl max-h-[85vh] flex flex-col")}>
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

export function WorkloadsSection({ owner, repo, onError }:
  { owner: string; repo: string; onError: (m: string) => void }) {
  const [workloads, setWorkloads] = useState<Workload[] | null>(null);
  // Non-null while the New Workload dialog is open; the value is its prefill.
  const [dialog, setDialog] = useState<NewWorkloadPrefill | null>(null);
  // Deployed Models (serving registry) — NOT runtimes, fetched separately so
  // the Models tab badge is truthful whichever tab is active.
  const [models, setModels] = useState<ServedModel[] | null>(null);
  const [deployOpen, setDeployOpen] = useState(false);
  // Pause policy (platform flag + deadline) and which Containers survive
  // SIGSTOP — both needed before a Pause button may light up (D12).
  const [quota, setQuota] = useState<WorkloadQuota | null>(null);
  const [noPauseContainers, setNoPauseContainers] = useState<Set<string>>(new Set());
  const [tab, setTab] = usePersistentState<WorkloadType>(
    `foundry.workloads.tab.${owner}/${repo}`, "development");

  useEffect(() => {
    getWorkloadQuota().then(setQuota).catch(() => setQuota(null));
    getContainers()
      .then((rows) => setNoPauseContainers(
        new Set(rows.filter((c) => c.supports_pause === false).map((c) => c.id))))
      .catch(() => { /* pause simply stays unavailable */ });
  }, []);
  const [consoleFor, setConsoleFor] = useState<Workload | null>(null);
  const [terminalFor, setTerminalFor] = useState<Workload | null>(null);
  const [sshFor, setSshFor] = useState<Workload | null>(null);
  const [logsFor, setLogsFor] = useState<Workload | null>(null);
  const [lakeFor, setLakeFor] = useState<Workload | null>(null);
  const [envFor, setEnvFor] = useState<Workload | null>(null);
  const [metricsFor, setMetricsFor] = useState<Workload | null>(null);
  const [manageFor, setManageFor] = useState<Workload | null>(null);
  const confirm = useConfirm();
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

  // Backstop only: the project stream drives refreshes now, but if it is down
  // a transitioning Workload should still land on its final state.
  const transitioning = workloads?.some((w) => isRunning(w) && w.state !== "running") ?? false;
  usePolling(load, 15000, transitioning);

  // Deployed Models: one list fetch, then a 10s poll only while a deployment
  // is mid-transition (deploying/promoting).
  const loadModels = useCallback(() => {
    getServedModels(owner, repo)
      .then((r) => setModels(r.models))
      .catch(() => setModels((prev) => prev ?? []));
  }, [owner, repo]);
  useEffect(() => { loadModels(); }, [loadModels]);
  const modelsTransitioning = (models ?? []).some((m) => isTransitioning(m.deployment));
  usePolling(loadModels, 10000, modelsTransitioning);

  const connect = (id: string) => { window.open(`/runtimes/${id}/open`, "_blank"); };

  const remove = async (w: Workload) => {
    // Codespaces model: uncommitted work lives on the PV. Name the actual
    // damage when we can read it, rather than warning in the abstract.
    let dirty = 0;
    if (w.state === "running") {
      try { dirty = (await wlGit(w.id)).dirty; } catch { /* no git, or not up */ }
    }
    const warning = dirty > 0
      ? `${dirty} uncommitted change${dirty === 1 ? "" : "s"} on its volume will be LOST. `
      : "Uncommitted changes on its volume will be lost. ";
    if (!(await confirm({
      title: `Delete Workload "${w.name}"?`,
      description: `${warning}Commit and push first if you want to keep them.`,
      confirmLabel: "Delete Workload",
      destructive: true,
    }))) return;
    try { await deleteWorkload(owner, repo, w.id); toast.success("Workload deleted"); load(); }
    catch (e) { const m = (e as Error).message; onError(m); toast.error(m); }
  };

  const act = async (fn: Promise<unknown>) => {
    try { await fn; load(); } catch (e) { onError((e as Error).message); }
  };

  // Grouped client-side from the list already fetched — no per-tab request.
  const counts = countByType(workloads ?? []);
  const shown = (workloads ?? []).filter((w) => w.type === tab);
  const typeCard = WORKLOAD_TYPES.find((t) => t.id === tab)!;

  // PV-source candidates for the Deploy Model wizard: the caller's own
  // running Development Workloads in this project.
  const devRuntimes = (workloads ?? [])
    .filter((w) => w.type === "development" && w.state === "running" && w.mine);

  // ONE stream for the whole project — every Workload, not just the visible
  // tab, so switching tabs does not restart the history.
  const { metrics, statuses } = useProjectMetrics(owner, repo, (workloads ?? []).map((w) => w.id));

  // The stream carries status, but a tile needs the whole DTO — refetch the
  // list when the stream reports a Workload has moved.
  useEffect(() => {
    if (!workloads) return;
    if (workloads.some((w) => statuses[w.id] && statuses[w.id] !== w.status)) load();
  }, [statuses, workloads, load]);

  const actions: WorkloadActions = {
    connect: (w) => connect(w.id),
    start: (w) => act(resumeWorkload(owner, repo, w.id)),
    stop: (w) => act(hibernateWorkload(owner, repo, w.id)),
    pause: (w) => act(pauseWorkload(w.id)),
    unpause: (w) => act(unpauseWorkload(w.id)),
    terminal: setTerminalFor,
    ssh: setSshFor,
    logs: setLogsFor,
    metrics: setMetricsFor,
    env: setEnvFor,
    lake: setLakeFor,
    share: (w) => share(w.id),
    manage: setManageFor,
    console: setConsoleFor,
    publish: (w) => setDialog({ type: "application", subdomain: slugify(w.name || "app") }),
    remove,
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle as="h2" className="flex items-center gap-2 text-lg">
          <Cpu className="h-5 w-5 text-primary" /> Workloads
        </CardTitle>
        <CardAction>
          {tab === "model" ? (
            <button onClick={() => setDeployOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90">
              <Plus className="h-4 w-4" /> Deploy Model
            </button>
          ) : (
            <button onClick={() => setDialog({})}
              className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90">
              <Plus className="h-4 w-4" /> New Workload
            </button>
          )}
        </CardAction>
      </CardHeader>
      <CardContent>
        <WorkloadTabs counts={counts} active={tab} onChange={setTab}
          modelCount={models === null ? null : models.length} />

        <div className="pt-3">
          {tab === "model" ? (
            <ModelsGrid owner={owner} repo={repo} models={models}
              onRefresh={loadModels} onDeploy={() => setDeployOpen(true)} onError={onError} />
          ) : workloads === null ? (
            <p className="text-sm text-muted-foreground">Loading Workloads…</p>
          ) : shown.length === 0 ? (
            <EmptyState icon={<Cpu />} title={`No ${typeCard.label} Workloads`}
              description={typeCard.blurb}
              action={
                <button onClick={() => setDialog({})}
                  className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90">
                  <Plus className="h-4 w-4" /> New Workload
                </button>
              } />
          ) : (
            /* 3 columns >=1280px, 2 at 900-1279, 1 below — never 4, so tiles
               stay near-square. Grid stretch gives row-mates equal heights. */
            <div className="grid gap-3 grid-cols-1 min-[900px]:grid-cols-2 xl:grid-cols-3">
              {shown.map((w) => (
                <WorkloadTile key={w.id} workload={w} metrics={metrics} actions={actions}
                  pause={{
                    enabled: quota?.pause.enabled ?? false,
                    maxMinutes: quota?.pause.max_minutes ?? 0,
                    containerSupports: !(w.containerId && noPauseContainers.has(w.containerId)),
                  }}
                  star={<StarToggle type="workload" id={w.id} name={w.name} size="sm" />} />
              ))}
            </div>
          )}
        </div>
      </CardContent>
      {terminalFor && <WorkloadTerminalModal workload={terminalFor} onClose={() => setTerminalFor(null)} />}
      {sshFor && <SshConnectModal workload={sshFor} onClose={() => setSshFor(null)} />}
      {logsFor && <LogViewerModal runtimeId={logsFor.id} name={logsFor.name} onClose={() => setLogsFor(null)} />}
      {lakeFor && <LakeAccessModal workload={lakeFor} onClose={() => setLakeFor(null)} />}
      {envFor && <EnvInjectedModal owner={owner} repo={repo} workload={envFor} onClose={() => setEnvFor(null)} />}
      {metricsFor && <RuntimeMetricsModal workload={metricsFor} onClose={() => setMetricsFor(null)} />}
      {manageFor && <AppManageModal workload={manageFor} onClose={() => setManageFor(null)} onError={onError} />}
      {consoleFor && <AgentConsoleModal workload={consoleFor} onClose={() => setConsoleFor(null)} onError={onError} />}
      {dialog && (
        <NewWorkloadDialog owner={owner} repo={repo} prefill={dialog}
          existingNames={(workloads ?? []).map((w) => w.name)}
          onClose={() => setDialog(null)} onProvisioned={load}
          onModelType={() => { setDialog(null); setTab("model"); setDeployOpen(true); }} />
      )}
      {deployOpen && (
        <DeployModelDialog owner={owner} repo={repo} runtimes={devRuntimes}
          onClose={() => setDeployOpen(false)} onDeployed={loadModels} />
      )}
    </Card>
  );
}
