"use client";

import { useCallback, useEffect, useState } from "react";
import { ChevronRight, Package as PackageIcon, Plus, Trash2, Upload, X } from "lucide-react";
import { useToast } from "@catalyst/ui";
import { SettingsShell } from "@/components/settings-nav";
import { SettingsBackLink } from "@/components/settings-back-link";
import {
  createPackage, deletePackage, getPackages, updatePackage,
  type Package, type PackageReq,
} from "@/lib/api";

/** Parse requirements.txt text into {name, version} rows. Handles ==, >=,
 * <=, ~=, comments, and blank lines. */
function parseRequirements(text: string): PackageReq[] {
  const out: PackageReq[] = [];
  for (const raw of text.split("\n")) {
    const line = raw.replace(/#.*$/, "").trim();
    if (!line || line.startsWith("-")) continue;
    const m = line.match(/^([A-Za-z0-9._-]+(?:\[[A-Za-z0-9,_-]+\])?)\s*(?:(==|>=|<=|~=|>|<)\s*([A-Za-z0-9.*+!_-]+))?/);
    if (m?.[1]) out.push(m[3] ? { name: m[1], version: m[3] } : { name: m[1] });
  }
  return out;
}

/** Editable requirement rows + add-one control, shared by create and edit. */
function ReqEditor({ reqs, onChange }: { reqs: PackageReq[]; onChange: (r: PackageReq[]) => void }) {
  const [name, setName] = useState("");
  const [version, setVersion] = useState("");
  const add = () => {
    const n = name.trim();
    if (!n) return;
    onChange([...reqs, version.trim() ? { name: n, version: version.trim() } : { name: n }]);
    setName(""); setVersion("");
  };
  return (
    <div>
      <ul className="divide-y rounded border bg-background/60 mb-2 max-h-48 overflow-auto">
        {reqs.length === 0 && <li className="px-3 py-2 text-xs text-muted-foreground">No packages yet — add below or drop a requirements.txt.</li>}
        {reqs.map((r, i) => (
          <li key={`${r.name}-${i}`} className="flex items-center gap-2 px-3 py-1.5 text-sm font-mono">
            <span>{r.name}</span>
            {r.version && <span className="text-muted-foreground text-xs">=={r.version}</span>}
            <button onClick={() => onChange(reqs.filter((_, j) => j !== i))} title="Remove"
              className="ml-auto p-1 rounded hover:bg-secondary text-status-error"><Trash2 className="h-3.5 w-3.5" /></button>
          </li>
        ))}
      </ul>
      <div className="flex items-center gap-2">
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder="package name"
          onKeyDown={(e) => e.key === "Enter" && add()}
          className="flex-1 rounded-md border bg-background px-2 py-1.5 text-sm font-mono" />
        <input value={version} onChange={(e) => setVersion(e.target.value)} placeholder="version (optional)"
          onKeyDown={(e) => e.key === "Enter" && add()}
          className="w-36 rounded-md border bg-background px-2 py-1.5 text-sm font-mono" />
        <button onClick={add} className="inline-flex items-center gap-1 rounded-md border px-2.5 py-1.5 text-sm hover:bg-secondary">
          <Plus className="h-4 w-4" /> Add
        </button>
      </div>
    </div>
  );
}

export default function PackagesPage() {
  const [rows, setRows] = useState<Package[] | null>(null);
  const [creating, setCreating] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);
  const toast = useToast();

  const load = useCallback(() => {
    getPackages().then(setRows).catch((e) => toast.error((e as Error).message));
  }, [toast]);
  useEffect(load, [load]);

  const onDelete = async (id: string) => {
    if (!window.confirm("Delete this package bundle?")) return;
    try { await deletePackage(id); toast.success("Bundle deleted"); load(); }
    catch (e) { toast.error((e as Error).message); }
  };

  return (
    <SettingsShell active="packages">
      <SettingsBackLink />
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold flex items-center gap-2">
          <PackageIcon className="h-6 w-6 text-primary" /> Packages
        </h1>
        <button onClick={() => setCreating(true)}
          className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90">
          <Plus className="h-4 w-4" /> New bundle
        </button>
      </div>
      <p className="text-sm text-muted-foreground">
        Package bundles pip-install into a container at provision. Pick one in the
        provisioning panel on any Project page.
      </p>
      <div className="glow-hover rounded-lg border bg-card p-4">
        {rows === null ? (
          <p className="text-sm text-muted-foreground">Loading…</p>
        ) : rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">No package bundles yet.</p>
        ) : (
          <ul className="divide-y">
            {rows.map((p) => (
              <li key={p.id}>
                <div className="flex items-center gap-2 py-2 text-sm">
                  <button onClick={() => setOpenId(openId === p.id ? null : p.id)}
                    className="flex items-center gap-2 flex-1 text-left hover:text-primary">
                    <ChevronRight className={`h-4 w-4 transition-transform ${openId === p.id ? "rotate-90" : ""}`} />
                    <PackageIcon className="h-4 w-4 text-muted-foreground" />
                    <span className="font-medium">{p.name}</span>
                    <span className="text-xs text-muted-foreground">
                      {p.requirements?.length ?? 0} package{(p.requirements?.length ?? 0) === 1 ? "" : "s"}
                    </span>
                  </button>
                  <button onClick={() => onDelete(p.id)} title="Delete bundle"
                    className="p-1 rounded hover:bg-secondary text-status-error"><Trash2 className="h-4 w-4" /></button>
                </div>
                {openId === p.id && (
                  <BundleEditor pkg={p} onSaved={() => { toast.success("Bundle updated"); load(); }}
                    onError={(m) => toast.error(m)} />
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
      {creating && (
        <PackageDialog onClose={() => setCreating(false)}
          onDone={() => { setCreating(false); toast.success("Bundle created"); load(); }}
          onError={(m) => toast.error(m)} />
      )}
    </SettingsShell>
  );
}

function BundleEditor({ pkg, onSaved, onError }:
  { pkg: Package; onSaved: () => void; onError: (m: string) => void }) {
  const [reqs, setReqs] = useState<PackageReq[]>(pkg.requirements ?? []);
  const [busy, setBusy] = useState(false);
  const dirty = JSON.stringify(reqs) !== JSON.stringify(pkg.requirements ?? []);
  const save = async () => {
    setBusy(true);
    try { await updatePackage(pkg.id, { requirements: reqs }); onSaved(); }
    catch (e) { onError((e as Error).message); } finally { setBusy(false); }
  };
  return (
    <div className="ml-6 mb-3 rounded-md border bg-background/40 p-3">
      <ReqEditor reqs={reqs} onChange={setReqs} />
      <div className="flex justify-end mt-2">
        <button onClick={save} disabled={!dirty || busy}
          className="rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90 disabled:opacity-50">
          {busy ? "Saving…" : "Save changes"}
        </button>
      </div>
    </div>
  );
}

function PackageDialog({ onClose, onDone, onError }:
  { onClose: () => void; onDone: () => void; onError: (m: string) => void }) {
  const [name, setName] = useState("");
  const [reqs, setReqs] = useState<PackageReq[]>([]);
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);

  const onDrop = async (e: React.DragEvent) => {
    e.preventDefault();
    setDragging(false);
    const file = e.dataTransfer.files?.[0];
    if (!file) return;
    const text = await file.text();
    const parsed = parseRequirements(text);
    if (parsed.length === 0) { onError("No packages found in that file"); return; }
    setReqs((prev) => [...prev, ...parsed.filter((p) => !prev.some((x) => x.name === p.name))]);
    if (!name && file.name.toLowerCase() !== "requirements.txt") {
      setName(file.name.replace(/\.[^.]+$/, ""));
    }
  };

  const save = async () => {
    if (!name.trim()) { onError("Name is required"); return; }
    if (reqs.length === 0) { onError("Add at least one package"); return; }
    setBusy(true);
    try { await createPackage({ name: name.trim(), requirements: reqs }); onDone(); }
    catch (e) { onError((e as Error).message); } finally { setBusy(false); }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/50 flex items-center justify-center p-4">
      <div className="bg-card border rounded-lg w-full max-w-lg"
        onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}>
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
          <div className={`rounded-md border-2 border-dashed p-3 text-center text-sm transition-colors ${dragging ? "border-primary bg-primary/10 text-primary" : "border-border text-muted-foreground"}`}>
            <Upload className="h-4 w-4 inline mr-1.5 -mt-0.5" />
            Drop a <code>requirements.txt</code> here to import its packages
          </div>
          <ReqEditor reqs={reqs} onChange={setReqs} />
        </div>
        <div className="flex justify-end p-3 border-t">
          <button onClick={save} disabled={busy}
            className="rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90 disabled:opacity-50">
            {busy ? "Creating…" : "Create bundle"}
          </button>
        </div>
      </div>
    </div>
  );
}
