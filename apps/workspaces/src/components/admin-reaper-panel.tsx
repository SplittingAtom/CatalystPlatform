"use client";

import { useEffect, useState } from "react";
import { Shield } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle, useConfirm, useToast } from "@catalyst/ui";
import {
  getReaper, getReaperPreview, wlDelete, wlHibernate, putReaper,
  type ReaperConfig, type ReaperPreview,
} from "@/lib/api";

/** Admin-only: idle-reclamation rules, dry-run preview, and bulk actions. */
export function AdminReaperPanel({ onActed }: { onActed: () => void }) {
  const [cfg, setCfg] = useState<ReaperConfig | null>(null);
  const [preview, setPreview] = useState<ReaperPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const confirm = useConfirm();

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
    const count = `${ids.length} Runtime${ids.length === 1 ? "" : "s"}`;
    if (!(await confirm(action === "hibernate"
      ? { title: `Hibernate ${count} now?`, confirmLabel: `Hibernate ${count}` }
      : { title: `Delete ${count} now?`, confirmLabel: `Delete ${count}`, destructive: true }))) return;
    setBusy(true);
    let ok = 0;
    for (const id of ids) {
      try { await (action === "hibernate" ? wlHibernate(id) : wlDelete(id)); ok++; }
      catch { /* per-instance failures surface in the count */ }
    }
    toast.success(`${action} applied to ${ok}/${ids.length}`);
    setPreview(null);
    setBusy(false);
    onActed();
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle as="h2" className="flex items-center gap-2">
          <Shield className="h-4 w-4 text-primary" /> Admin — idle reclamation rules
        </CardTitle>
      </CardHeader>
      <CardContent>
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
      </CardContent>
    </Card>
  );
}
