"use client";

import { useCallback, useEffect, useState } from "react";
import { Boxes, Plug, FileText, Moon, Sun, Trash2, RefreshCw, X, Cpu } from "lucide-react";
import { StatusDot, Sparkline, useToast } from "@catalyst/ui";
import type { StatusDotStatus } from "@catalyst/ui";
import { SettingsShell } from "@/components/settings-nav";
import {
  getAllInstances, getMe, getReaper, getReaperPreview, giDelete,
  giHibernate, giLogs, giMetrics, giResume, putReaper,
  type Instance, type ReaperConfig, type ReaperPreview,
} from "@/lib/api";
import { ageFrom } from "@/lib/age";
import { GitBadge } from "@/components/git-badge";
import { Shield } from "lucide-react";

const RUNNING = new Set(["ready", "starting", "provisioning", "pending"]);
function dot(s: string): StatusDotStatus {
  if (s === "ready") return "success";
  if (s === "error") return "error";
  if (s === "stopped") return "neutral";
  return "warning";
}

export default function InstancesPage() {
  const [rows, setRows] = useState<Instance[] | null>(null);
  const [logsFor, setLogsFor] = useState<Instance | null>(null);
  const [isAdmin, setIsAdmin] = useState(false);
  const toast = useToast();

  useEffect(() => {
    getMe().then((m) => setIsAdmin(m.is_admin)).catch(() => {});
  }, []);

  const load = useCallback(() => {
    getAllInstances().then(setRows).catch((e) => toast.error((e as Error).message));
  }, [toast]);
  useEffect(() => {
    load();
    const t = setInterval(load, 8000);
    return () => clearInterval(t);
  }, [load]);

  const act = async (p: Promise<unknown>, ok: string) => {
    try { await p; toast.success(ok); load(); }
    catch (e) { toast.error((e as Error).message); }
  };
  const connect = (id: string) => { window.open(`/instances/${id}/open`, "_blank"); };

  return (
    <SettingsShell active="instances">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold flex items-center gap-2">
          <Boxes className="h-6 w-6 text-primary" /> Instances
        </h1>
        <button onClick={load} className="p-1.5 rounded hover:bg-secondary" title="Refresh">
          <RefreshCw className="h-4 w-4" />
        </button>
      </div>
      <div className="glow-hover rounded-lg border bg-card p-4">
        {rows === null ? (
          <p className="text-sm text-muted-foreground">Loading…</p>
        ) : rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">No running instances. Provision one from a project.</p>
        ) : (
          <ul className="divide-y">
            {rows.map((i) => (
              <li key={i.id} className="flex items-center gap-2 py-2 text-sm">
                <StatusDot status={dot(i.status)} />
                <span className="font-medium">{i.name}</span>
                <span className="text-xs text-muted-foreground">{i.container}</span>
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
                  <span className="text-xs text-muted-foreground border rounded-full px-2 py-0.5"
                    title="Provisioned by another member">{i.owner_name || "teammate"}</span>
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
                        <button onClick={() => act(giHibernate(i.id), "Hibernated")} title="Hibernate" className="p-1.5 rounded hover:bg-secondary"><Moon className="h-4 w-4" /></button>
                      ) : (
                        <button onClick={() => act(giResume(i.id), "Resuming")} title="Resume" className="p-1.5 rounded hover:bg-secondary"><Sun className="h-4 w-4" /></button>
                      )}
                      <button onClick={() => { if (window.confirm(`Delete instance "${i.name}"?`)) act(giDelete(i.id), "Deleted"); }}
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
      {logsFor && <LogsModal instance={logsFor} onClose={() => setLogsFor(null)} />}
    </SettingsShell>
  );
}

/** Admin-only: idle-reclamation rules, dry-run preview, and bulk actions. */
function AdminReaperPanel({ onActed }: { onActed: () => void }) {
  const [cfg, setCfg] = useState<ReaperConfig | null>(null);
  const [preview, setPreview] = useState<ReaperPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const toast = useToast();

  useEffect(() => { getReaper().then(setCfg).catch(() => {}); }, []);
  if (!cfg) return null;

  const save = async () => {
    setBusy(true);
    try { setCfg(await putReaper(cfg)); toast.success("Rules saved — applied on the next sweep"); }
    catch (e) { toast.error((e as Error).message); } finally { setBusy(false); }
  };
  const runPreview = async () => {
    setBusy(true);
    try { setPreview(await getReaperPreview()); }
    catch (e) { toast.error((e as Error).message); } finally { setBusy(false); }
  };
  const bulk = async (ids: string[], action: "hibernate" | "delete") => {
    if (!ids.length) return;
    if (!window.confirm(`${action === "hibernate" ? "Hibernate" : "DELETE"} ${ids.length} instance(s) now?`)) return;
    setBusy(true);
    let ok = 0;
    for (const id of ids) {
      try { await (action === "hibernate" ? giHibernate(id) : giDelete(id)); ok++; }
      catch { /* per-instance failures surface in the count */ }
    }
    toast.success(`${action} applied to ${ok}/${ids.length}`);
    setPreview(null);
    setBusy(false);
    onActed();
  };

  return (
    <div className="glow-hover rounded-lg border bg-card p-4">
      <h2 className="text-sm font-semibold mb-3 flex items-center gap-2">
        <Shield className="h-4 w-4 text-primary" /> Admin — idle reclamation rules
      </h2>
      <div className="flex flex-wrap items-end gap-4 text-sm">
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={cfg.hibernate_enabled}
            onChange={(e) => setCfg({ ...cfg, hibernate_enabled: e.target.checked })} />
          Hibernate idle after
          <input type="number" min={1} max={168} value={cfg.idle_hibernate_hours}
            onChange={(e) => setCfg({ ...cfg, idle_hibernate_hours: Number(e.target.value) })}
            className="w-16 rounded border bg-background px-1.5 py-0.5" /> h
        </label>
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={cfg.delete_enabled}
            onChange={(e) => setCfg({ ...cfg, delete_enabled: e.target.checked })} />
          Delete hibernated after
          <input type="number" min={1} max={365} value={cfg.delete_after_hibernated_days}
            onChange={(e) => setCfg({ ...cfg, delete_after_hibernated_days: Number(e.target.value) })}
            className="w-16 rounded border bg-background px-1.5 py-0.5" /> d
        </label>
        <button onClick={save} disabled={busy}
          className="rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90 disabled:opacity-50">
          Save rules
        </button>
        <button onClick={runPreview} disabled={busy}
          className="rounded-md border px-3 py-1.5 text-sm hover:bg-secondary disabled:opacity-50">
          Dry-run preview
        </button>
      </div>
      <p className="text-xs text-muted-foreground mt-2">
        Idle = sustained low CPU (metrics-server), not just uptime. The reconciler applies these
        rules on its sweep; deletes remove the volume — use Storage → Commit &amp; push first.
      </p>
      {preview && (
        <div className="mt-3 grid md:grid-cols-2 gap-3 text-sm">
          <div className="rounded border p-2">
            <div className="flex items-center justify-between mb-1">
              <span className="text-xs uppercase tracking-wide text-muted-foreground">
                Would hibernate ({preview.would_hibernate.length})
              </span>
              <button onClick={() => bulk(preview.would_hibernate.map((w) => w.id), "hibernate")}
                disabled={busy || !preview.would_hibernate.length}
                className="text-xs text-primary hover:underline disabled:opacity-40">Hibernate all now</button>
            </div>
            {preview.would_hibernate.length === 0 ? <p className="text-xs text-muted-foreground">none</p> :
              preview.would_hibernate.map((w) => <p key={w.id} className="font-mono text-xs">{w.name} <span className="text-muted-foreground">({w.owner})</span></p>)}
          </div>
          <div className="rounded border border-status-error/40 p-2">
            <div className="flex items-center justify-between mb-1">
              <span className="text-xs uppercase tracking-wide text-status-error">
                Would delete ({preview.would_delete.length})
              </span>
              <button onClick={() => bulk(preview.would_delete.map((w) => w.id), "delete")}
                disabled={busy || !preview.would_delete.length}
                className="text-xs text-status-error hover:underline disabled:opacity-40">Delete all now</button>
            </div>
            {preview.would_delete.length === 0 ? <p className="text-xs text-muted-foreground">none</p> :
              preview.would_delete.map((w) => <p key={w.id} className="font-mono text-xs">{w.name} <span className="text-muted-foreground">({w.owner})</span></p>)}
          </div>
        </div>
      )}
    </div>
  );
}

function MiniSparks({ id }: { id: string }) {
  const [cpu, setCpu] = useState<number[]>([]);
  const [mem, setMem] = useState<number[]>([]);
  useEffect(() => {
    let active = true;
    const poll = () => giMetrics(id).then((m) => {
      if (!active) return;
      const c = m.cpus ? (m.cpu_millicores / (m.cpus * 1000)) * 100 : m.cpu_millicores;
      const me = m.memory_mb ? (m.memory_mib / m.memory_mb) * 100 : m.memory_mib;
      setCpu((h) => [...h, c].slice(-24));
      setMem((h) => [...h, me].slice(-24));
    }).catch(() => {});
    poll();
    const t = setInterval(poll, 5000);
    return () => { active = false; clearInterval(t); };
  }, [id]);
  return (
    <span className="flex items-center gap-2">
      <span className="flex items-center gap-1" title="CPU"><Cpu className="h-3 w-3 text-muted-foreground" /><Sparkline data={cpu} max={100} width={56} height={16} /></span>
      <span className="flex items-center gap-1" title="Memory"><span className="text-[10px] text-muted-foreground">MEM</span><Sparkline data={mem} max={100} width={56} height={16} /></span>
    </span>
  );
}

function LogsModal({ instance, onClose }: { instance: Instance; onClose: () => void }) {
  const [logs, setLogs] = useState("Loading…");
  const load = useCallback(() => {
    giLogs(instance.id).then((r) => setLogs(r.logs || "(no output yet)"))
      .catch((e) => setLogs(`Error: ${(e as Error).message}`));
  }, [instance.id]);
  useEffect(() => { load(); const t = setInterval(load, 4000); return () => clearInterval(t); }, [load]);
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
