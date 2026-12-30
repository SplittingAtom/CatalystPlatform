"use client";

import { useCallback, useEffect, useState } from "react";
import { Clock, Database, FolderGit2, GitCommit, HardDrive, Lock, LockOpen, Server, SquareTerminal, Trash2, Users } from "lucide-react";
import {
  Card, CardAction, CardContent, CardHeader, CardTitle, Tile, useConfirm, usePrompt, useToast,
} from "@catalyst/ui";
import { SettingsShell } from "@/components/settings-nav";
import { SettingsBackLink } from "@/components/settings-back-link";
import { InspectTerminalModal } from "@/components/inspect-terminal-modal";
import {
  commitWorkload, deleteVolume, getAllWorkloads, getLonghorn, getVolumes,
  pinVolume, purgeOrphanedVolumes,
  type LonghornMetrics, type Volume,
} from "@/lib/api";
import { splitProjectRef, toWorkloads, type Workload } from "@/lib/workload";

const fmtDate = (s?: string | null) => (s ? new Date(s).toLocaleDateString() : null);
function reapIn(s?: string | null): string | null {
  if (!s) return null;
  const ms = new Date(s).getTime() - Date.now();
  if (ms <= 0) return "reaping soon";
  const h = Math.floor(ms / 3.6e6);
  const d = Math.floor(h / 24);
  return d >= 1 ? `reaps in ${d}d ${h % 24}h` : `reaps in ${h}h`;
}

const RUNNING = new Set(["ready", "starting", "provisioning", "pending"]);

/** Volumes bucketed by their Runtime's Workspace, workspaces sorted A→Z with
 * unassociated volumes last. */
function groupByWorkspace(vols: Volume[]): Array<[string, Volume[]]> {
  const groups = new Map<string, Volume[]>();
  for (const v of vols) {
    const ws = splitProjectRef(v.project_ref).workspace ?? "No workspace";
    groups.set(ws, [...(groups.get(ws) ?? []), v]);
  }
  return [...groups.entries()].sort(([a], [b]) => {
    if (a === "No workspace") return 1;
    if (b === "No workspace") return -1;
    return a.localeCompare(b);
  });
}

export default function StoragePage() {
  const [vols, setVols] = useState<Volume[] | null>(null);
  const [lh, setLh] = useState<LonghornMetrics | null>(null);
  const [instances, setWorkloads] = useState<Workload[]>([]);
  const [busyNs, setBusyNs] = useState<string | null>(null);
  const [inspecting, setInspecting] = useState<Volume | null>(null);
  const toast = useToast();
  const confirm = useConfirm();
  const prompt = usePrompt();

  const load = useCallback(() => {
    getVolumes().then(setVols).catch((e) => toast.error((e as Error).message));
    getLonghorn().then(setLh).catch(() => setLh({ available: false }));
    getAllWorkloads().then((r) => setWorkloads(toWorkloads(r))).catch(() => {});
  }, [toast]);
  useEffect(load, [load]);

  // Per-user provisioned GiB from live instances (owner labels).
  const byUser = new Map<string, number>();
  for (const i of instances) {
    const key = i.ownerName || "unknown";
    byUser.set(key, (byUser.get(key) || 0) + (i.storageGb || 0));
  }
  const userRows = [...byUser.entries()].sort((a, b) => b[1] - a[1]);

  const onDelete = async (v: Volume) => {
    if (!(await confirm({
      title: `Delete the volume for "${v.instance}"?`,
      description: "The data is permanently removed.",
      confirmLabel: "Delete volume",
      destructive: true,
    }))) return;
    setBusyNs(v.namespace);
    try { await deleteVolume(v.namespace); toast.success("Volume deleted"); load(); }
    catch (e) { toast.error((e as Error).message); }
    finally { setBusyNs(null); }
  };

  const onCommit = async (v: Volume) => {
    const message = await prompt({
      title: `Commit and push "${v.instance}"`,
      label: "Commit message",
      defaultValue: "checkpoint from Catalyst Foundry",
      confirmLabel: "Commit and push",
      // compute cuts the message at 200 characters
      validate: (m) => (m.length > 200 ? "Use at most 200 characters." : null),
    });
    if (message === null) return;
    setBusyNs(v.namespace);
    try {
      const r = await commitWorkload(v.id!, message);
      if (r.committed) toast.success(`Pushed ${r.commit_sha} to the project repo`);
      else toast.toast("Nothing to commit — working tree clean");
    } catch (e) { toast.error((e as Error).message); }
    finally { setBusyNs(null); }
  };

  const onPin = async (v: Volume) => {
    setBusyNs(v.namespace);
    try {
      await pinVolume(v.namespace, !v.locked);
      toast.success(v.locked ? "Unpinned — reaper re-armed" : "Pinned — kept, exempt from the reaper");
      load();
    } catch (e) { toast.error((e as Error).message); }
    finally { setBusyNs(null); }
  };

  const onPurgeAll = async () => {
    const n = (vols ?? []).filter((v) => v.orphaned && !v.locked).length;
    if (!(await confirm({
      title: `Clear ${n} orphaned volume${n === 1 ? "" : "s"}?`,
      description: "Data is permanently removed. Pinned volumes are skipped.",
      confirmLabel: `Clear ${n} volume${n === 1 ? "" : "s"}`,
      destructive: true,
    }))) return;
    setBusyNs("__all__");
    try {
      const r = await purgeOrphanedVolumes();
      toast.success(`Cleared ${r.purged} orphaned volume(s)${r.skipped_locked ? ` · ${r.skipped_locked} pinned skipped` : ""}`);
      load();
    } catch (e) { toast.error((e as Error).message); }
    finally { setBusyNs(null); }
  };

  return (
    <SettingsShell active="storage">
      <SettingsBackLink />
      <h1 className="text-2xl font-semibold flex items-center gap-2">
        <HardDrive className="h-6 w-6 text-primary" /> Storage
      </h1>

      {/* Longhorn + usage tiles */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <Tile title="Longhorn capacity" icon={<Server />}
          value={lh?.available ? `${lh.used_gib} / ${lh.capacity_gib} GiB` : "—"}
          footer={lh?.available ? `${lh.available_gib} GiB free · ${lh.node_count} nodes` : "Longhorn API unavailable"} />
        <Tile title="Volumes" icon={<Database />}
          value={lh?.available ? `${lh.volume_count}` : `${vols?.length ?? "—"}`}
          footer={lh?.available
            ? (lh.degraded_count ? `⚠ ${lh.degraded_count} degraded` : "all healthy")
            : "from Runtime records"} />
        <Tile title="Provisioned" icon={<HardDrive />}
          value={`${(vols ?? []).reduce((s, v) => s + v.storage_gb, 0)} GiB`}
          footer={`${(vols ?? []).filter((v) => v.orphaned).length} orphaned`} />
        <Tile title="Top user" icon={<Users />}
          value={userRows[0] ? `${userRows[0][1]} GiB` : "—"}
          footer={userRows[0] ? userRows[0][0] : "no live Runtimes"} />
      </div>

      {/* per-user breakdown */}
      {userRows.length > 0 && (
        <Card>
          <CardHeader>
            <CardTitle as="h2" className="flex items-center gap-2">
              <Users className="h-4 w-4 text-primary" /> Storage by user (live Runtimes)
            </CardTitle>
          </CardHeader>
          <CardContent>
            <ul className="text-sm space-y-1">
              {userRows.map(([user, gib]) => {
                const max = userRows[0][1] || 1;
                return (
                  <li key={user} className="flex items-center gap-2">
                    <span className="w-32 truncate">{user}</span>
                    <div className="flex-1 h-2 rounded bg-secondary overflow-hidden">
                      <div className="h-full bg-primary/60" style={{ width: `${(100 * gib) / max}%` }} />
                    </div>
                    <span className="w-16 text-right text-xs text-muted-foreground">{gib} GiB</span>
                  </li>
                );
              })}
            </ul>
          </CardContent>
        </Card>
      )}

      {/* volume list with actions */}
      <Card>
        <CardHeader>
          <CardTitle as="h2" className="flex items-center gap-2">
            <Database className="h-4 w-4 text-primary" /> Volumes
          </CardTitle>
          {(vols ?? []).some((v) => v.orphaned && !v.locked) && (
            <CardAction>
              <button onClick={onPurgeAll} disabled={busyNs === "__all__"}
                title="Hard-delete every orphaned volume now (pinned skipped)"
                className="inline-flex items-center gap-1 rounded border px-2 py-1 text-xs text-status-error hover:bg-secondary disabled:opacity-50">
                <Trash2 className="h-3.5 w-3.5" /> Clear all orphaned
              </button>
            </CardAction>
          )}
        </CardHeader>
        <CardContent>
          {vols === null ? (
            <p className="text-sm text-muted-foreground">Loading…</p>
          ) : vols.length === 0 ? (
            <p className="text-sm text-muted-foreground">No volumes.</p>
          ) : (
            groupByWorkspace(vols).map(([workspace, group]) => (
            <div key={workspace} className="mb-3 last:mb-0">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-muted-foreground uppercase tracking-wide mt-2 mb-1">
                <FolderGit2 className="h-3.5 w-3.5" /> {workspace}
                <span className="font-normal normal-case tracking-normal">
                  · {group.length} volume{group.length === 1 ? "" : "s"} · {group.reduce((s, v) => s + v.storage_gb, 0)} GiB
                </span>
              </div>
            <ul className="divide-y">
              {group.map((v) => (
                <li key={v.namespace} className="flex items-center gap-2 py-2 text-sm">
                  <HardDrive className={`h-4 w-4 shrink-0 ${v.orphaned ? "text-status-error" : "text-muted-foreground"}`} />
                  <span className="font-mono">{v.instance}</span>
                  {splitProjectRef(v.project_ref).project && (
                    <span className="text-xs text-muted-foreground border rounded-full px-2 py-0.5" title="Project">
                      {splitProjectRef(v.project_ref).project}
                    </span>
                  )}
                  <span className="text-xs text-muted-foreground">{v.storage_gb} GiB · {v.status}</span>
                  {v.owner_name && <span className="text-xs text-muted-foreground border rounded-full px-2 py-0.5">{v.owner_name}</span>}
                  {v.provisioned_at && (
                    <span className="text-xs text-muted-foreground hidden md:inline" title={`Provisioned ${new Date(v.provisioned_at).toLocaleString()}${v.provisioned_by ? ` by ${v.provisioned_by}` : ""}`}>
                      since {fmtDate(v.provisioned_at)}
                    </span>
                  )}
                  {v.orphaned && <span className="text-xs text-status-error border border-status-error/40 rounded px-1.5">orphaned</span>}
                  {v.orphaned && v.locked ? (
                    <span className="text-xs text-primary border border-primary/40 rounded px-1.5 inline-flex items-center gap-1">
                      <Lock className="h-3 w-3" /> pinned
                    </span>
                  ) : v.orphaned && v.reap_at ? (
                    <span className="text-xs text-muted-foreground inline-flex items-center gap-1" title={`Auto-deleted ${new Date(v.reap_at).toLocaleString()}`}>
                      <Clock className="h-3 w-3" /> {reapIn(v.reap_at)}
                    </span>
                  ) : null}
                  <div className="ml-auto flex items-center gap-1">
                    {(v.orphaned || v.status === "stopped" || v.status === "error") && v.mine !== false && (
                      <button onClick={() => setInspecting(v)}
                        title="Inspect — open a terminal on this volume (git installed) to browse or recover files"
                        className="inline-flex items-center gap-1 rounded border px-2 py-1 text-xs hover:bg-secondary">
                        <SquareTerminal className="h-3.5 w-3.5" /> Inspect
                      </button>
                    )}
                    {!v.orphaned && v.mine !== false && RUNNING.has(v.status) && v.id && (
                      <button onClick={() => onCommit(v)} disabled={busyNs === v.namespace}
                        title="Commit & push project files to the repo"
                        className="inline-flex items-center gap-1 rounded border px-2 py-1 text-xs hover:bg-secondary disabled:opacity-50">
                        <GitCommit className="h-3.5 w-3.5" /> Commit &amp; push
                      </button>
                    )}
                    {v.orphaned && v.mine !== false && (
                      <button onClick={() => onPin(v)} disabled={busyNs === v.namespace}
                        title={v.locked ? "Unpin — re-arm the reaper" : "Pin — keep this volume (exempt from the reaper)"}
                        className={`p-1.5 rounded hover:bg-secondary disabled:opacity-50 ${v.locked ? "text-primary" : "text-muted-foreground"}`}>
                        {v.locked ? <Lock className="h-4 w-4" /> : <LockOpen className="h-4 w-4" />}
                      </button>
                    )}
                    {v.orphaned && v.mine !== false && (
                      <button onClick={() => onDelete(v)} disabled={busyNs === v.namespace}
                        title="Delete orphaned volume now"
                        className="p-1.5 rounded hover:bg-secondary text-status-error disabled:opacity-50">
                        <Trash2 className="h-4 w-4" />
                      </button>
                    )}
                  </div>
                </li>
              ))}
            </ul>
            </div>
            ))
          )}
        </CardContent>
      </Card>

      {inspecting && (
        <InspectTerminalModal
          namespace={inspecting.namespace}
          workload={inspecting.instance}
          onClose={() => setInspecting(null)}
        />
      )}
    </SettingsShell>
  );
}
