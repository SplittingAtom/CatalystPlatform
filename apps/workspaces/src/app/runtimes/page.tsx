"use client";

import { useCallback, useEffect, useState } from "react";
import { Boxes, Plug, FileText, FolderGit2, Moon, Sun, Trash2, RefreshCw, Cpu } from "lucide-react";
import { Card, CardContent, StatusDot, Sparkline, useConfirm, useToast } from "@catalyst/ui";
import type { StatusDotStatus } from "@catalyst/ui";
import { SettingsShell } from "@/components/settings-nav";
import { SettingsBackLink } from "@/components/settings-back-link";
import {
  getAllWorkloads, getMe, wlDelete, wlHibernate, wlMetrics, wlResume,
} from "@/lib/api";
import { LogViewerModal } from "@/components/log-viewer-modal";
import {
  splitProjectRef, toWorkloads, WORKLOAD_TYPES,
  type Workload, type WorkloadType,
} from "@/lib/workload";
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

type TypeTab = "all" | WorkloadType;

export default function RuntimesPage() {
  const [rows, setRows] = useState<Workload[] | null>(null);
  const [logsFor, setLogsFor] = useState<Workload | null>(null);
  const [isAdmin, setIsAdmin] = useState(false);
  const [tab, setTab] = useState<TypeTab>("all");
  const toast = useToast();
  const confirm = useConfirm();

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
  const onDelete = async (id: string, name: string) => {
    if (!(await confirm({
      title: `Delete Runtime "${name}"?`,
      confirmLabel: "Delete Runtime",
      destructive: true,
    }))) return;
    act(wlDelete(id), "Deleted");
  };
  const connect = (id: string) => { window.open(`/runtimes/${id}/open`, "_blank"); };

  const countFor = (t: TypeTab) =>
    t === "all" ? (rows?.length ?? 0) : (rows?.filter((r) => r.type === t).length ?? 0);
  const visible = rows === null ? null
    : tab === "all" ? rows : rows.filter((r) => r.type === tab);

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

      {/* Workload-type tabs */}
      <div className="flex items-center gap-1 border-b">
        {([{ id: "all" as TypeTab, label: "All" },
          ...WORKLOAD_TYPES.map((t) => ({ id: t.id as TypeTab, label: t.label }))]).map((t) => (
          <button key={t.id} onClick={() => setTab(t.id)}
            aria-current={tab === t.id ? "page" : undefined}
            className={`px-3 py-2 text-sm font-medium border-b-2 transition-colors ${
              tab === t.id ? "border-primary text-primary" : "border-transparent text-muted-foreground hover:text-foreground"
            }`}>
            {t.label}
            <span className="ml-1.5 text-xs text-muted-foreground">{countFor(t.id)}</span>
          </button>
        ))}
      </div>

      <Card>
        <CardContent>
          {visible === null ? (
            <p className="text-sm text-muted-foreground">Loading…</p>
          ) : visible.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              {tab === "all" ? "No Runtimes. Provision one from a project."
                : `No ${tab} Runtimes.`}
            </p>
          ) : (
            <ul className="divide-y">
              {visible.map((i) => {
                const canAct = isAdmin || i.mine !== false;
                const ref = splitProjectRef(i.projectRef);
                return (
                  <li key={i.id} className="py-2 text-sm">
                    <div className="flex items-center gap-2">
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
                      {i.status === "ready" && canAct && <GitBadge id={i.id} />}
                      {i.status === "ready" && <MiniSparks id={i.id} />}
                      <div className="ml-auto flex items-center gap-1">
                        {canAct && (
                          <>
                            <button onClick={() => setLogsFor(i)} title="Logs" className="p-1.5 rounded hover:bg-secondary"><FileText className="h-4 w-4" /></button>
                            {i.status === "ready" && (
                              <button onClick={() => connect(i.id)} title="Connect" className="p-1.5 rounded hover:bg-secondary"><Plug className="h-4 w-4" /></button>
                            )}
                            {RUNNING.has(i.status) ? (
                              // Applications refuse hibernate (compute 409s) — hide it.
                              i.type !== "application" && (
                                <button onClick={() => act(wlHibernate(i.id), "Hibernated")} title="Hibernate" className="p-1.5 rounded hover:bg-secondary"><Moon className="h-4 w-4" /></button>
                              )
                            ) : (
                              <button onClick={() => act(wlResume(i.id), "Resuming")} title="Start" className="p-1.5 rounded hover:bg-secondary"><Sun className="h-4 w-4" /></button>
                            )}
                            <button onClick={() => onDelete(i.id, i.name)}
                              title="Delete" className="p-1.5 rounded hover:bg-secondary text-status-error"><Trash2 className="h-4 w-4" /></button>
                          </>
                        )}
                      </div>
                    </div>
                    {/* Second line: the Workspace and Project this Runtime belongs to. */}
                    <div className="flex items-center gap-1.5 pl-6 mt-0.5 text-xs text-muted-foreground">
                      <FolderGit2 className="h-3.5 w-3.5" />
                      {ref.workspace && ref.project ? (
                        <a href={`/projects/${encodeURIComponent(ref.workspace)}/${encodeURIComponent(ref.project)}`}
                          className="hover:text-primary hover:underline">
                          <span className="font-medium">{ref.workspace}</span>
                          <span className="mx-1">/</span>
                          <span>{ref.project}</span>
                        </a>
                      ) : (
                        <span>no project association</span>
                      )}
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </CardContent>
      </Card>
      {isAdmin && <AdminReaperPanel onActed={load} />}
      {logsFor && <LogViewerModal runtimeId={logsFor.id} name={logsFor.name} onClose={() => setLogsFor(null)} />}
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
