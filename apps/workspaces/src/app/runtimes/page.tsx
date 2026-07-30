"use client";

import { useCallback, useEffect, useState } from "react";
import { Boxes, Plug, FileText, Moon, Sun, Trash2, RefreshCw, X, Cpu } from "lucide-react";
import { StatusDot, Sparkline, useToast } from "@catalyst/ui";
import type { StatusDotStatus } from "@catalyst/ui";
import { SettingsShell } from "@/components/settings-nav";
import { SettingsBackLink } from "@/components/settings-back-link";
import {
  getAllWorkloads, getMe, wlDelete, wlHibernate, wlLogs, wlMetrics, wlResume,
} from "@/lib/api";
import { toWorkloads, type Workload } from "@/lib/workload";
import { AdminReaperPanel } from "@/components/admin-reaper-panel";
import { ageFrom } from "@/lib/age";
import { GitBadge } from "@/components/git-badge";
import { usePolling } from "@/lib/use-polling";

const RUNNING = new Set(["ready", "starting", "provisioning", "pending"]);
function dot(s: string): StatusDotStatus {
  if (s === "ready") return "success";
  if (s === "error") return "error";
  if (s === "stopped") return "neutral";
  return "warning";
}

export default function RuntimesPage() {
  const [rows, setRows] = useState<Workload[] | null>(null);
  const [logsFor, setLogsFor] = useState<Workload | null>(null);
  const [isAdmin, setIsAdmin] = useState(false);
  const toast = useToast();

  useEffect(() => {
    getMe().then((m) => setIsAdmin(m.is_admin)).catch(() => {});
  }, []);

  const load = useCallback(() => {
    getAllWorkloads().then((r) => setRows(toWorkloads(r))).catch((e) => toast.error((e as Error).message));
  }, [toast]);
  // Refresh every 8s, paused while the tab is hidden.
  usePolling(load, 8000);

  const act = async (p: Promise<unknown>, ok: string) => {
    try { await p; toast.success(ok); load(); }
    catch (e) { toast.error((e as Error).message); }
  };
  const connect = (id: string) => { window.open(`/runtimes/${id}/open`, "_blank"); };

  return (
    <SettingsShell active="runtimes">
      <SettingsBackLink />
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold flex items-center gap-2">
          <Boxes className="h-6 w-6 text-primary" /> Runtimes
        </h1>
        <button onClick={load} className="p-1.5 rounded hover:bg-secondary" title="Refresh">
          <RefreshCw className="h-4 w-4" />
        </button>
      </div>
      <div className="glow-hover rounded-lg border bg-card p-4">
        {rows === null ? (
          <p className="text-sm text-muted-foreground">Loading…</p>
        ) : rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">No Runtimes. Provision one from a project.</p>
        ) : (
          <ul className="divide-y">
            {rows.map((i) => (
              <li key={i.id} className="flex items-center gap-2 py-2 text-sm">
                <StatusDot status={dot(i.status)} />
                <span className="font-medium">{i.name}</span>
                <span className="text-xs text-muted-foreground">{i.container}</span>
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
                  <span className="text-xs text-muted-foreground border rounded-full px-2 py-0.5"
                    title="Provisioned by another member">{i.ownerName || "teammate"}</span>
                )}
                {i.status === "ready" && i.mine !== false && <GitBadge id={i.id} />}
                {i.status === "ready" && <MiniSparks id={i.id} />}
                <div className="ml-auto flex items-center gap-1">
                  {i.mine !== false && (
                    <>
                      <button onClick={() => setLogsFor(i)} title="Logs" className="p-1.5 rounded hover:bg-secondary"><FileText className="h-4 w-4" /></button>
                      {i.status === "ready" && (
                        <button onClick={() => connect(i.id)} title="Connect" className="p-1.5 rounded hover:bg-secondary"><Plug className="h-4 w-4" /></button>
                      )}
                      {RUNNING.has(i.status) ? (
                        <button onClick={() => act(wlHibernate(i.id), "Hibernated")} title="Hibernate" className="p-1.5 rounded hover:bg-secondary"><Moon className="h-4 w-4" /></button>
                      ) : (
                        <button onClick={() => act(wlResume(i.id), "Resuming")} title="Resume" className="p-1.5 rounded hover:bg-secondary"><Sun className="h-4 w-4" /></button>
                      )}
                      <button onClick={() => { if (window.confirm(`Delete Runtime "${i.name}"?`)) act(wlDelete(i.id), "Deleted"); }}
                        title="Delete" className="p-1.5 rounded hover:bg-secondary text-status-error"><Trash2 className="h-4 w-4" /></button>
                    </>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>
      {isAdmin && <AdminReaperPanel onActed={load} />}
      {logsFor && <LogsModal workload={logsFor} onClose={() => setLogsFor(null)} />}
    </SettingsShell>
  );
}

function MiniSparks({ id }: { id: string }) {
  const [cpu, setCpu] = useState<number[]>([]);
  const [mem, setMem] = useState<number[]>([]);
  const poll = useCallback(() => {
    wlMetrics(id).then((m) => {
      const c = m.cpus ? (m.cpu_millicores / (m.cpus * 1000)) * 100 : m.cpu_millicores;
      const me = m.memory_mb ? (m.memory_mib / m.memory_mb) * 100 : m.memory_mib;
      setCpu((h) => [...h, c].slice(-24));
      setMem((h) => [...h, me].slice(-24));
    }).catch(() => {});
  }, [id]);
  // Per-row sparkline: 10s, paused while the tab is hidden (was 5s, always on).
  usePolling(poll, 10000);
  return (
    <span className="flex items-center gap-2">
      <span className="flex items-center gap-1" title="CPU"><Cpu className="h-3 w-3 text-muted-foreground" /><Sparkline data={cpu} max={100} width={56} height={16} /></span>
      <span className="flex items-center gap-1" title="Memory"><span className="text-[10px] text-muted-foreground">MEM</span><Sparkline data={mem} max={100} width={56} height={16} /></span>
    </span>
  );
}

function LogsModal({ workload, onClose }: { workload: Workload; onClose: () => void }) {
  const [logs, setLogs] = useState("Loading…");
  const load = useCallback(() => {
    wlLogs(workload.id).then((r) => setLogs(r.logs || "(no output yet)"))
      .catch((e) => setLogs(`Error: ${(e as Error).message}`));
  }, [workload.id]);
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
