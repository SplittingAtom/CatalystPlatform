"use client";

import { useCallback, useEffect, useState } from "react";
import { X, Rocket, RotateCcw, HeartPulse, AlertTriangle, Camera, ArrowUpCircle, TerminalSquare } from "lucide-react";
import { DIALOG_OVERLAY, DIALOG_SURFACE, cn, StatusDot, useConfirm, useToast } from "@catalyst/ui";
import {
  createSnapshot, deployRuntime, getRuntimeDeploys, getRuntimeHealth, getSnapshots,
  rollbackRuntime, upgradeRuntime,
  type DeployRecord, type RuntimeHealth, type Snapshot,
} from "@/lib/api";
import { toWorkloads, type Workload } from "@/lib/workload";

const HEALTH_DOT: Record<string, "success" | "warning" | "error" | "neutral"> = {
  ok: "success", starting: "warning", degraded: "warning",
  crashed: "error", stopped: "neutral",
};

const CONFIG_SOURCE_LABEL: Record<string, string> = {
  foundry_yaml: "from the repo's foundry.yaml",
  panel: "configured at provision time",
  container: "Container default",
};

/** Application management (v1.3 D2/D6/D10): health + crash reason + pre-crash
 * logs, git-ref deploy, rollback over the last 5 SHAs, and access info. */
export function AppManageModal({ workload, onClose, onError }:
  { workload: Workload; onClose: () => void; onError: (m: string) => void }) {
  const [health, setHealth] = useState<RuntimeHealth | null>(null);
  const [deploys, setDeploys] = useState<DeployRecord[]>([]);
  const [snapshots, setSnapshots] = useState<Snapshot[]>([]);
  const [ref, setRef] = useState("");
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const confirm = useConfirm();

  const load = useCallback(() => {
    getRuntimeHealth(workload.id).then(setHealth).catch(() => {});
    getRuntimeDeploys(workload.id).then((d) => setDeploys(d.deploys)).catch(() => {});
    getSnapshots(workload.id).then((d) => setSnapshots(d.snapshots)).catch(() => {});
  }, [workload.id]);

  const doSnapshot = async () => {
    setBusy(true);
    try { const r = await createSnapshot(workload.id); toast.success(`Snapshot ${r.snapshot.slice(0, 12)}…`); load(); }
    catch (e) { onError((e as Error).message); toast.error((e as Error).message); }
    finally { setBusy(false); }
  };
  const doUpgrade = async () => {
    if (!(await confirm({
      title: "Upgrade to the Container's latest version?",
      description: "The PV (app state) is retained.",
      confirmLabel: "Upgrade",
    }))) return;
    setBusy(true);
    try { const r = await upgradeRuntime(workload.id); toast.success(`Upgraded${r.version_number ? ` to v${r.version_number}` : ""} (PV retained)`); load(); }
    catch (e) { onError((e as Error).message); toast.error((e as Error).message); }
    finally { setBusy(false); }
  };
  useEffect(() => { load(); const t = setInterval(load, 8000); return () => clearInterval(t); }, [load]);

  const doDeploy = async () => {
    if (!ref.trim()) return;
    setBusy(true);
    try { const r = await deployRuntime(workload.id, ref.trim()); toast.success(`Deployed ${r.commit_sha}`); setRef(""); load(); }
    catch (e) { onError((e as Error).message); toast.error((e as Error).message); }
    finally { setBusy(false); }
  };
  const doRollback = async (sha?: string) => {
    setBusy(true);
    try { const r = await rollbackRuntime(workload.id, sha); toast.success(`Rolled back to ${r.commit_sha}`); load(); }
    catch (e) { onError((e as Error).message); toast.error((e as Error).message); }
    finally { setBusy(false); }
  };

  const url = workload.subdomain
    ? `https://${workload.subdomain}.app.foundry.atom.splittingatom.io` : null;

  return (
    <div className={cn(DIALOG_OVERLAY, "flex items-center justify-center p-4")}>
      <div className={cn(DIALOG_SURFACE, "w-full max-w-xl max-h-[85vh] overflow-auto")}>
        <div className="flex items-center gap-2 p-3 border-b">
          <Rocket className="h-4 w-4 text-primary" />
          <span className="font-semibold">Manage — {workload.name}</span>
          <button onClick={onClose} className="ml-auto p-1 rounded hover:bg-secondary"><X className="h-4 w-4" /></button>
        </div>
        <div className="p-4 space-y-4 text-sm">
          {/* Access */}
          <div className="flex items-center gap-2 flex-wrap">
            {url && <a href={url} target="_blank" rel="noreferrer" className="text-primary hover:underline font-mono text-xs">{url}</a>}
            {workload.accessTier && <span className="text-[10px] rounded-full border px-1.5 py-0.5 text-muted-foreground">{workload.accessTier}</span>}
          </div>

          {/* Health */}
          <div className="rounded-md border p-3">
            <div className="flex items-center gap-2">
              <HeartPulse className="h-4 w-4 text-primary" />
              <span className="font-medium">Health</span>
              <span className="ml-auto flex items-center gap-1.5 text-xs">
                <StatusDot status={HEALTH_DOT[health?.health ?? "starting"] ?? "neutral"} />
                {health?.health ?? "…"}{typeof health?.restart_count === "number" ? ` · ${health.restart_count} restarts` : ""}
              </span>
            </div>
            <p className="text-xs text-muted-foreground mt-1">Single replica — one workload, no rolling redundancy.</p>
            {health?.crash_reason && (
              <div className="mt-2 text-xs">
                <p className="flex items-center gap-1 text-status-error"><AlertTriangle className="h-3 w-3" /> {health.crash_reason}</p>
                {health.pre_crash_logs && (
                  <pre className="mt-1 rounded border bg-background/60 p-2 overflow-auto max-h-40 whitespace-pre-wrap text-[11px]">{health.pre_crash_logs}</pre>
                )}
              </div>
            )}
          </div>

          {/* Process (Run-from-repo / foundry.yaml apps) */}
          {workload.appCommand && (
            <div className="rounded-md border p-3">
              <div className="flex items-center gap-2">
                <TerminalSquare className="h-4 w-4 text-primary" />
                <span className="font-medium">Process</span>
                {workload.appPort != null && (
                  <span className="ml-auto text-xs text-muted-foreground">port {workload.appPort}</span>
                )}
              </div>
              <pre className="mt-2 rounded border bg-background/60 p-2 overflow-auto max-h-24 whitespace-pre-wrap text-[11px] font-mono">{workload.appCommand}</pre>
              <p className="text-xs text-muted-foreground mt-1">
                {CONFIG_SOURCE_LABEL[workload.configSource ?? ""] ?? "process config"}
                {workload.appHealthPath ? ` · health ${workload.appHealthPath}` : ""}
              </p>
            </div>
          )}

          {/* Deploy */}
          <div className="rounded-md border p-3">
            <span className="font-medium">Deploy a git ref</span>
            <div className="flex items-center gap-2 mt-2">
              <input value={ref} onChange={(e) => setRef(e.target.value)} placeholder="branch, tag, or SHA"
                className="flex-1 rounded-md border bg-background px-2 py-1 text-xs font-mono" />
              <button onClick={doDeploy} disabled={busy || !ref.trim()}
                className="inline-flex items-center gap-1 rounded-md bg-primary text-primary-foreground px-2.5 py-1 text-xs font-medium disabled:opacity-50">
                <Rocket className="h-3 w-3" /> Deploy
              </button>
            </div>
            {deploys.length > 0 && (
              <ul className="mt-3 space-y-1">
                {deploys.map((d, idx) => (
                  <li key={d.sha + idx} className="flex items-center gap-2 text-xs">
                    <span className="font-mono">{d.sha}</span>
                    <span className="text-muted-foreground truncate">{d.ref}{d.note ? ` (${d.note})` : ""}</span>
                    {idx === 0 && <span className="text-[10px] text-status-success">current</span>}
                    {idx > 0 && (
                      <button onClick={() => doRollback(d.sha)} disabled={busy} title="Roll back to this SHA"
                        className="ml-auto inline-flex items-center gap-1 rounded border px-1.5 py-0.5 hover:bg-secondary disabled:opacity-50">
                        <RotateCcw className="h-3 w-3" /> rollback
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            )}
            {deploys.length === 0 && <p className="text-xs text-muted-foreground mt-2">No deploys yet — deploy a ref to start history (last 5 kept).</p>}
          </div>

          {/* State + upgrades (D11) */}
          <div className="rounded-md border p-3">
            <div className="flex items-center gap-2">
              <Camera className="h-4 w-4 text-primary" />
              <span className="font-medium">State &amp; upgrades</span>
              <div className="ml-auto flex items-center gap-1">
                <button onClick={doSnapshot} disabled={busy} title="Longhorn snapshot of the app's volume"
                  className="inline-flex items-center gap-1 rounded-md border px-2 py-1 text-xs hover:bg-secondary disabled:opacity-50">
                  <Camera className="h-3 w-3" /> Snapshot
                </button>
                <button onClick={doUpgrade} disabled={busy} title="Bump to the Container's latest version (PV retained)"
                  className="inline-flex items-center gap-1 rounded-md border px-2 py-1 text-xs hover:bg-secondary disabled:opacity-50">
                  <ArrowUpCircle className="h-3 w-3" /> Upgrade
                </button>
              </div>
            </div>
            <p className="text-xs text-muted-foreground mt-1">App state lives on the PV — it survives hibernate/resume and Container upgrades.</p>
            {snapshots.length > 0 && (
              <ul className="mt-2 space-y-1">
                {snapshots.slice(0, 5).map((s) => (
                  <li key={s.name} className="flex items-center gap-2 text-xs">
                    <span className="font-mono truncate max-w-[16rem]">{s.name}</span>
                    {s.created && <span className="ml-auto text-muted-foreground">{new Date(s.created).toLocaleString()}</span>}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
