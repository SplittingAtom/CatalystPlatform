"use client";

import { useCallback, useEffect, useState } from "react";
import { X, UserPlus, Trash2, Settings } from "lucide-react";
import { DIALOG_OVERLAY, DIALOG_SURFACE, cn, useConfirm, useToast } from "@catalyst/ui";
import {
  addCollaborator, addMember, deleteWorkspace, getCatalystUsers, getCollaborators, getMembers,
  removeCollaborator, removeMember, type CatalystUser,
} from "@/lib/api";

type Row = { username: string; full_name?: string; kind: string };

/**
 * Settings dialog for a Workspace (org members: Owner/Member) or a Project
 * (repo collaborators: read/write/admin). `repo` omitted => workspace mode.
 */
export function SettingsDialog({ org, repo, onClose }:
  { org: string; repo?: string; onClose: () => void }) {
  const isProject = !!repo;
  const [rows, setRows] = useState<Row[] | null>(null);
  const [users, setUsers] = useState<CatalystUser[]>([]);
  const [email, setEmail] = useState("");
  const [level, setLevel] = useState(isProject ? "write" : "Member");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const confirm = useConfirm();

  const load = useCallback(() => {
    setError(null);
    const p = isProject
      ? getCollaborators(org, repo!).then((cs) => cs.map((c) => ({ username: c.username, full_name: c.full_name, kind: c.permission })))
      : getMembers(org).then((ms) => ms.map((m) => ({ username: m.username, full_name: m.full_name, kind: m.role })));
    p.then(setRows).catch((e) => setError((e as Error).message));
  }, [isProject, org, repo]);

  useEffect(() => {
    load();
    getCatalystUsers().then(setUsers).catch(() => setUsers([]));
  }, [load]);

  const add = async () => {
    if (!email) return;
    setBusy(true); setError(null);
    try {
      if (isProject) await addCollaborator(org, repo!, email, level);
      else await addMember(org, email, level);
      toast.success(`${isProject ? "Collaborator" : "Member"} added`);
      setEmail("");
      load();
    } catch (e) { const m = (e as Error).message; setError(m); toast.error(m); } finally { setBusy(false); }
  };

  const remove = async (username: string) => {
    try {
      if (isProject) await removeCollaborator(org, repo!, username);
      else await removeMember(org, username);
      load();
    } catch (e) { setError((e as Error).message); }
  };

  const levels = isProject ? ["read", "write", "admin"] : ["Member", "Owner"];

  return (
    <div className={cn(DIALOG_OVERLAY, "flex items-center justify-center p-4")}>
      <div className={cn(DIALOG_SURFACE, "w-full max-w-lg")}>
        <div className="flex items-center gap-2 p-3 border-b">
          <Settings className="h-4 w-4 text-primary" />
          <span className="font-semibold">
            {isProject ? `${org}/${repo}` : org} — {isProject ? "Collaborators" : "Members"}
          </span>
          <button onClick={onClose} className="ml-auto p-1 rounded hover:bg-secondary"><X className="h-4 w-4" /></button>
        </div>

        <div className="p-3 space-y-3">
          <div className="flex items-end gap-2">
            <label className="flex-1 text-sm">
              <span className="block text-muted-foreground mb-1">Catalyst user</span>
              <input list="cat-users" value={email} onChange={(e) => setEmail(e.target.value)}
                placeholder="email@…" className="w-full rounded-md border bg-background px-2 py-1.5 text-sm" />
              <datalist id="cat-users">
                {users.map((u) => <option key={u.email} value={u.email}>{u.display_name}</option>)}
              </datalist>
            </label>
            <label className="text-sm">
              <span className="block text-muted-foreground mb-1">{isProject ? "Permission" : "Role"}</span>
              <select value={level} onChange={(e) => setLevel(e.target.value)}
                className="rounded-md border bg-background px-2 py-1.5 text-sm">
                {levels.map((l) => <option key={l} value={l}>{l}</option>)}
              </select>
            </label>
            <button onClick={add} disabled={busy || !email}
              className="inline-flex items-center gap-1 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90 disabled:opacity-50">
              <UserPlus className="h-4 w-4" /> Add
            </button>
          </div>

          {error && <p className="text-sm text-status-error">{error}</p>}

          {rows === null ? (
            <p className="text-sm text-muted-foreground">Loading…</p>
          ) : rows.length === 0 ? (
            <p className="text-sm text-muted-foreground">No {isProject ? "collaborators" : "members"} yet.</p>
          ) : (
            <ul className="divide-y">
              {rows.map((r) => (
                <li key={r.username} className="flex items-center gap-2 py-2 text-sm">
                  <span className="font-medium">{r.username}</span>
                  {r.full_name && <span className="text-muted-foreground">{r.full_name}</span>}
                  <span className="text-xs border rounded px-1.5 text-muted-foreground">{r.kind}</span>
                  <button onClick={() => remove(r.username)} title="Remove"
                    className="ml-auto p-1 rounded hover:bg-secondary text-status-error"><Trash2 className="h-4 w-4" /></button>
                </li>
              ))}
            </ul>
          )}

          {!isProject && (
            <div className="mt-4 pt-3 border-t border-status-error/30">
              <p className="text-xs uppercase tracking-wide text-status-error mb-2">Danger zone</p>
              <button
                onClick={async () => {
                  if (!(await confirm({
                    title: `Delete workspace "${org}"?`,
                    description: "All its projects and Runtimes are deleted with it. This can't be undone.",
                    confirmLabel: "Delete workspace and contents",
                    destructive: true,
                  }))) return;
                  try { await deleteWorkspace(org, true); toast.success("Workspace deleted"); window.location.href = "/"; }
                  catch (e) { const m = (e as Error).message; setError(m); toast.error(m); }
                }}
                className="inline-flex items-center gap-1.5 rounded-md border border-status-error/40 text-status-error px-3 py-1.5 text-sm hover:bg-status-error/10">
                <Trash2 className="h-4 w-4" /> Delete this workspace
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
