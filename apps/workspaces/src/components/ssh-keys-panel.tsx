"use client";

import { useCallback, useEffect, useState } from "react";
import { KeyRound } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle, useToast } from "@catalyst/ui";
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
    <Card>
      <CardHeader>
        <CardTitle as="h2" className="flex items-center gap-2">
          <KeyRound className="h-4 w-4 text-primary" /> SSH keys
        </CardTitle>
        <CardDescription>
          Public keys for SSH / VS Code Remote-SSH access to your development
          Workloads. Changes reach running Workloads within seconds.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <SshKeysSection keys={keys} onChanged={load} toastError={toast.error} />
      </CardContent>
    </Card>
  );
}
