"use client";

import { useCallback, useEffect, useState } from "react";
import { KeyRound } from "lucide-react";
import { useToast } from "@catalyst/ui";
import { listWorkspaceSshKeys, type WorkspaceSshKey } from "@/lib/api";
import { SshKeysSection } from "@/components/ssh-keys-section";

/**
 * Self-contained SSH-key manager for the Settings page. Available to every
 * user (not admin-gated): the keys grant access to the caller's OWN
 * development Workloads only.
 */
export function SshKeysPanel() {
  const [keys, setKeys] = useState<WorkspaceSshKey[] | null>(null);
  const toast = useToast();

  const load = useCallback(() => {
    listWorkspaceSshKeys().then(setKeys).catch(() => setKeys([]));
  }, []);
  useEffect(() => { load(); }, [load]);

  return (
    <div className="rounded-lg border bg-card p-4">
      <h2 className="text-sm font-semibold flex items-center gap-2 mb-1">
        <KeyRound className="h-4 w-4 text-primary" /> SSH keys
      </h2>
      <p className="text-xs text-muted-foreground mb-3">
        Public keys for SSH / VS Code Remote-SSH access to your development
        Workloads. Changes reach running Workloads within seconds.
      </p>
      <SshKeysSection keys={keys} onChanged={load} toastError={toast.error} />
    </div>
  );
}
