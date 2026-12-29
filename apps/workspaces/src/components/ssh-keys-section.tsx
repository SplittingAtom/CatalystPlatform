"use client";

import { useState } from "react";
import { Plus, Trash2 } from "lucide-react";
import {
  addWorkspaceSshKey, deleteWorkspaceSshKey, type WorkspaceSshKey,
} from "@/lib/api";
import { useConfirm } from "@catalyst/ui";

/**
 * List + add + delete for the caller's workspace SSH keys. Shared by the
 * per-Workload SSH modal and the Settings panel; the parent owns the fetch
 * so both can refresh after a change.
 */
export function SshKeysSection({ keys, onChanged, toastError }: {
  keys: WorkspaceSshKey[] | null;
  onChanged: () => void;
  toastError: (m: string) => void;
}) {
  const confirm = useConfirm();
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const [publicKey, setPublicKey] = useState("");
  const [busy, setBusy] = useState(false);

  const add = async () => {
    if (!name.trim() || !publicKey.trim()) return;
    setBusy(true);
    try {
      await addWorkspaceSshKey(name.trim(), publicKey.trim());
      setName("");
      setPublicKey("");
      setAdding(false);
      onChanged();
    } catch (e) {
      toastError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const remove = async (k: WorkspaceSshKey) => {
    if (!(await confirm({
      title: `Remove key "${k.name}"?`,
      description: "Running Workloads lose access within seconds.",
      confirmLabel: "Remove key",
      destructive: true,
    }))) return;
    try {
      await deleteWorkspaceSshKey(k.id);
      onChanged();
    } catch (e) {
      toastError((e as Error).message);
    }
  };

  return (
    <div>
      <div className="flex items-center justify-between mb-1">
        <span className="text-xs uppercase tracking-wide text-muted-foreground">Your SSH keys</span>
        {!adding && (
          <button onClick={() => setAdding(true)}
            className="inline-flex items-center gap-1 text-xs text-primary hover:underline">
            <Plus className="h-3 w-3" /> Add key
          </button>
        )}
      </div>

      {keys === null ? (
        <p className="text-xs text-muted-foreground">Loading…</p>
      ) : keys.length === 0 && !adding ? (
        <p className="text-xs text-muted-foreground">No keys registered yet.</p>
      ) : (
        <ul className="divide-y border rounded-md">
          {keys.map((k) => (
            <li key={k.id} className="flex items-center gap-3 px-3 py-1.5 text-xs">
              <span className="font-medium shrink-0">{k.name}</span>
              <span className="font-mono text-muted-foreground truncate">{k.fingerprint}</span>
              <button onClick={() => remove(k)} aria-label={`Remove ${k.name}`}
                className="ml-auto p-1 rounded text-status-error hover:bg-status-error/10">
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </li>
          ))}
        </ul>
      )}

      {adding && (
        <div className="mt-2 space-y-2">
          <input value={name} onChange={(e) => setName(e.target.value)}
            placeholder="Key name (e.g. laptop)"
            className="w-full rounded-md border bg-background px-2 py-1 text-xs" />
          <textarea value={publicKey} onChange={(e) => setPublicKey(e.target.value)}
            placeholder="ssh-ed25519 AAAA… you@host"
            rows={3} spellCheck={false}
            className="w-full rounded-md border bg-background px-2 py-1 text-xs font-mono" />
          <div className="flex items-center gap-2">
            <button onClick={add} disabled={busy || !name.trim() || !publicKey.trim()}
              className="rounded-md bg-primary text-primary-foreground px-3 py-1 text-xs font-medium hover:opacity-90 disabled:opacity-50">
              {busy ? "Adding…" : "Add key"}
            </button>
            <button onClick={() => setAdding(false)}
              className="rounded-md border px-3 py-1 text-xs hover:bg-secondary">
              Cancel
            </button>
          </div>
          <p className="text-xs text-muted-foreground">
            Keys are written to your running development Workloads within seconds,
            and to new ones when they start.
          </p>
        </div>
      )}
    </div>
  );
}
