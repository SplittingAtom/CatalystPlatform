"use client";

import { useCallback, useEffect, useState } from "react";
import { ChevronRight, Package as PackageIcon, Plus, Trash2, Upload, X } from "lucide-react";
import { Card, CardContent, DialogClose, DialogTitle, Modal, UNSAVED_CHANGES, useConfirm, useToast } from "@catalyst/ui";
import { SettingsShell } from "@/components/settings-nav";
import { SettingsBackLink } from "@/components/settings-back-link";
import { parseRequirements, ReqEditor } from "@/components/package-req-editor";
import {
  createPackage, deletePackage, getPackages, updatePackage,
  type Package, type PackageReq,
} from "@/lib/api";

export default function PackagesPage() {
  const [rows, setRows] = useState<Package[] | null>(null);
  const [creating, setCreating] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);
  const toast = useToast();
  const confirm = useConfirm();

  const load = useCallback(() => {
    getPackages().then(setRows).catch((e) => toast.error((e as Error).message));
  }, [toast]);
  useEffect(load, [load]);

  const onDelete = async (id: string, bundle: string) => {
    if (!(await confirm({
      title: `Delete package bundle "${bundle}"?`,
      confirmLabel: "Delete bundle",
      destructive: true,
    }))) return;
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
      <Card>
        <CardContent>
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
                    <button onClick={() => onDelete(p.id, p.name)} title="Delete bundle"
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
        </CardContent>
      </Card>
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
  const dirty = name !== "" || reqs.length > 0;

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
    <Modal onClose={onClose} guard={dirty ? UNSAVED_CHANGES : null} className="max-w-lg"
        onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}>
      <div className="flex items-center gap-2 p-3 border-b">
        <PackageIcon className="h-4 w-4 text-primary" />
        <DialogTitle className="text-base leading-normal">New package bundle</DialogTitle>
        <DialogClose className="ml-auto p-1 rounded hover:bg-secondary" aria-label="Close"><X className="h-4 w-4" /></DialogClose>
      </div>
      <div className="p-3 space-y-3">
        <label className="text-sm block">
          <span className="block text-muted-foreground mb-1">Name</span>
          <input data-initial-focus value={name} onChange={(e) => setName(e.target.value)}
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
    </Modal>
  );
}
