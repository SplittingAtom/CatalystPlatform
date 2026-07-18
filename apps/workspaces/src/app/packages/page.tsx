"use client";

import { useCallback, useEffect, useState } from "react";
import { Package as PackageIcon, Plus, Trash2, X } from "lucide-react";
import { useToast } from "@catalyst/ui";
import { SettingsShell } from "@/components/settings-nav";
import { createPackage, deletePackage, getPackages, type Package } from "@/lib/api";

export default function PackagesPage() {
  const [rows, setRows] = useState<Package[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const toast = useToast();

  const load = useCallback(() => {
    getPackages().then(setRows).catch((e) => setError((e as Error).message));
  }, []);
  useEffect(load, [load]);

  const onDelete = async (id: string) => {
    if (!window.confirm("Delete this package bundle?")) return;
    try { await deletePackage(id); toast.success("Package deleted"); load(); }
    catch (e) { const m = (e as Error).message; setError(m); toast.error(m); }
  };

  return (
    <SettingsShell active="packages">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold flex items-center gap-2">
          <PackageIcon className="h-6 w-6 text-primary" /> Packages
        </h1>
        <button onClick={() => setCreating(true)}
          className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90">
          <Plus className="h-4 w-4" /> New bundle
        </button>
      </div>
      {error && <p className="text-sm text-status-error">{error}</p>}
      <div className="glow-hover rounded-lg border bg-card p-4">
        {rows === null ? (
          <p className="text-sm text-muted-foreground">Loading…</p>
        ) : rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">No package bundles — create one to install packages into containers.</p>
        ) : (
          <ul className="divide-y">
            {rows.map((p) => (
              <li key={p.id} className="flex items-center gap-2 py-2 text-sm">
                <PackageIcon className="h-4 w-4 text-muted-foreground" />
                <span className="font-medium">{p.name}</span>
                <button onClick={() => onDelete(p.id)} title="Delete"
                  className="ml-auto p-1 rounded hover:bg-secondary text-status-error"><Trash2 className="h-4 w-4" /></button>
              </li>
            ))}
          </ul>
        )}
      </div>
      {creating && (
        <PackageDialog onClose={() => setCreating(false)}
          onDone={() => { setCreating(false); toast.success("Package created"); load(); }}
          onError={(m) => toast.error(m)} />
      )}
    </SettingsShell>
  );
}

function PackageDialog({ onClose, onDone, onError }:
  { onClose: () => void; onDone: () => void; onError: (m: string) => void }) {
  const [name, setName] = useState("");
  const [reqs, setReqs] = useState("pandas\nnumpy");
  const [busy, setBusy] = useState(false);

  const save = async () => {
    if (!name.trim()) { onError("Name is required"); return; }
    setBusy(true);
    const requirements = reqs.split("\n").map((l) => l.trim()).filter(Boolean).map((l) => {
      const [n, v] = l.split(/[=<>~ ]+/, 2);
      return v ? { name: n, version: v } : { name: n };
    });
    try { await createPackage({ name: name.trim(), requirements }); onDone(); }
    catch (e) { onError((e as Error).message); } finally { setBusy(false); }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/50 flex items-center justify-center p-4">
      <div className="bg-card border rounded-lg w-full max-w-md">
        <div className="flex items-center gap-2 p-3 border-b">
          <PackageIcon className="h-4 w-4 text-primary" />
          <span className="font-semibold">New package bundle</span>
          <button onClick={onClose} className="ml-auto p-1 rounded hover:bg-secondary"><X className="h-4 w-4" /></button>
        </div>
        <div className="p-3 space-y-3">
          <label className="text-sm block">
            <span className="block text-muted-foreground mb-1">Name</span>
            <input value={name} onChange={(e) => setName(e.target.value)}
              className="w-full rounded-md border bg-background px-2 py-1.5 text-sm" />
          </label>
          <label className="text-sm block">
            <span className="block text-muted-foreground mb-1">Requirements (one per line, name or name==version)</span>
            <textarea value={reqs} onChange={(e) => setReqs(e.target.value)} spellCheck={false}
              className="w-full h-40 rounded-md border bg-background px-3 py-2 text-sm font-mono resize-y" />
          </label>
        </div>
        <div className="flex justify-end p-3 border-t">
          <button onClick={save} disabled={busy}
            className="rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90 disabled:opacity-50">
            {busy ? "Creating…" : "Create"}
          </button>
        </div>
      </div>
    </div>
  );
}
