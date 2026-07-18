"use client";

import { useCallback, useEffect, useState } from "react";
import { Plug, Moon, Sun, Trash2, Plus, Cpu, FileText, X, RefreshCw } from "lucide-react";
import { StatusDot, EmptyState, Sparkline, useToast } from "@catalyst/ui";
import type { StatusDotStatus } from "@catalyst/ui";
import {
  connectUrl, deleteInstance, getAdminContainers, getContainers, getInstanceLogs,
  getInstanceMetrics, getInstances, hibernateInstance, provisionInstance, resumeInstance,
  type Container, type Instance,
} from "@/lib/api";
import { ageFrom } from "@/lib/age";

const RUNNING = new Set(["ready", "starting", "provisioning", "pending"]);
function dot(status: string): StatusDotStatus {
  if (status === "ready") return "success";
  if (status === "error") return "error";
  if (status === "stopped") return "neutral";
  return "warning";
}

/** Modal streaming a running container's recent logs. */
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
  const [containerId, setContainerId] = useState("");
  const [runtimeStatus, setRuntimeStatus] = useState<Record<string, string>>({});
  const [storageGb, setStorageGb] = useState(5);
  const [cpus, setCpus] = useState(1);
  const [memoryMb, setMemoryMb] = useState(2048);
  const [busy, setBusy] = useState(false);
  const [logsFor, setLogsFor] = useState<Instance | null>(null);
  const toast = useToast();

  const load = useCallback(() => {
    getInstances(owner, repo).then(setInstances).catch((e) => onError((e as Error).message));
  }, [owner, repo, onError]);

  useEffect(() => {
    getAdminContainers().then((rows) =>
      setRuntimeStatus(Object.fromEntries(rows.map((r) => [r.id, r.status])))).catch(() => {});
    getContainers().then((c) => { setContainers(c); if (c[0]) setContainerId(c[0].id); })
      .catch((e) => onError((e as Error).message));
    load();
  }, [load, onError]);

  // Live-ish refresh while anything is transitioning.
  useEffect(() => {
    const transitioning = instances?.some((i) => RUNNING.has(i.status) && i.status !== "ready");
    if (!transitioning) return;
    const id = setInterval(load, 5000);
    return () => clearInterval(id);
  }, [instances, load]);

  const provision = async () => {
    if (!containerId) return;
    setBusy(true);
    try {
      await provisionInstance(owner, repo, {
        container_id: containerId, storage_gb: storageGb, cpus, memory_mb: memoryMb,
      });
      toast.success("Provisioning started");
      load();
    } catch (e) { const m = (e as Error).message; onError(m); toast.error(m); } finally { setBusy(false); }
  };

  const connect = async (id: string) => {
    try { const { url } = await connectUrl(owner, repo, id); if (url) window.open(url, "_blank"); }
    catch (e) { onError((e as Error).message); }
  };

  const remove = async (inst: Instance) => {
    // Codespaces model: uncommitted work lives on the PV. Warn explicitly.
    if (!window.confirm(
      `Delete instance "${inst.name}"?\n\nUncommitted changes on its volume will be lost. ` +
      `Commit and push first if you want to keep them.`)) return;
    try { await deleteInstance(owner, repo, inst.id); toast.success("Instance deleted"); load(); }
    catch (e) { const m = (e as Error).message; onError(m); toast.error(m); }
  };

  const act = async (fn: Promise<unknown>) => {
    try { await fn; load(); } catch (e) { onError((e as Error).message); }
  };

  return (
    <div className="glow-hover rounded-lg border bg-card p-4">
      <h2 className="text-lg font-semibold mb-3 flex items-center gap-2">
        <Cpu className="h-5 w-5 text-primary" /> Compute
      </h2>

      <div className="flex flex-wrap items-end gap-3 pb-4 border-b">
        <label className="text-sm">
          <span className="block text-muted-foreground mb-1">Container</span>
          <div className="flex items-center gap-2">
            <select value={containerId} onChange={(e) => setContainerId(e.target.value)}
              className="rounded-md border bg-background px-3 py-1.5 text-sm min-w-48">
              {containers.map((c) => {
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
          <span className="block text-muted-foreground mb-1">Volume (GiB)</span>
          <input type="number" min={1} max={100} value={storageGb}
            onChange={(e) => setStorageGb(Number(e.target.value))}
            className="rounded-md border bg-background px-3 py-1.5 text-sm w-24" />
        </label>
        <button onClick={provision} disabled={busy || !containerId}
          className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90 disabled:opacity-50">
          <Plus className="h-4 w-4" /> {busy ? "Provisioning…" : "Provision"}
        </button>
      </div>

      <div className="pt-3">
        {instances === null ? (
          <p className="text-sm text-muted-foreground">Loading instances…</p>
        ) : instances.length === 0 ? (
          <EmptyState icon={<Cpu />} title="No running containers"
            description="Provision one above to start working in this Project." />
        ) : (
          <ul className="space-y-2">
            {instances.map((i) => (
              <li key={i.id} className="flex items-center gap-3 rounded-md border px-3 py-2 text-sm">
                <StatusDot status={dot(i.status)} pulse={RUNNING.has(i.status) && i.status !== "ready"} />
                <span className="font-medium">{i.name}</span>
                <span className="text-xs text-muted-foreground">{i.status}</span>
                <span className="text-xs text-muted-foreground">{i.container}</span>
                {(i.cpus || i.memory_mb) && (
                  <span className="text-xs text-muted-foreground">
                    {i.cpus} vCPU · {i.memory_mb ? Math.round(i.memory_mb / 1024) : "?"} GiB
                  </span>
                )}
                {i.created_at && <span className="text-xs text-muted-foreground" title={i.created_at}>· up {ageFrom(i.created_at)}</span>}
                {i.status === "ready" && <InstanceSparklines owner={owner} repo={repo} id={i.id} />}
                <div className="ml-auto flex items-center gap-1">
                  <button onClick={() => setLogsFor(i)} title="Logs"
                    className="p-1.5 rounded hover:bg-secondary"><FileText className="h-4 w-4" /></button>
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
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>
      {logsFor && <LogsModal owner={owner} repo={repo} instance={logsFor} onClose={() => setLogsFor(null)} />}
    </div>
  );
}
