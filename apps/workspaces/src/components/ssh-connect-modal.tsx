"use client";

import { useCallback, useEffect, useState } from "react";
import { KeyRound, X } from "lucide-react";
import { DIALOG_OVERLAY, DIALOG_SURFACE, cn, useToast } from "@catalyst/ui";
import {
  getRuntimeSsh, listWorkspaceSshKeys,
  type RuntimeSshInfo, type WorkspaceSshKey,
} from "@/lib/api";
import { SshKeysSection } from "@/components/ssh-keys-section";
import type { Workload } from "@/lib/workload";

/**
 * SSH / VS Code Remote-SSH connect info for a development Workload.
 *
 * Shows the endpoint (stable across hibernate/resume), a paste-ready
 * ~/.ssh/config block, and inline key management — keys registered here are
 * written into the Workload's authorized_keys within seconds. Only the
 * owner's keys are authorized in v1; shared editors see a note.
 */
export function SshConnectModal({ workload, onClose }: {
  workload: Workload; onClose: () => void;
}) {
  const [info, setInfo] = useState<RuntimeSshInfo | null>(null);
  const [infoError, setInfoError] = useState("");
  const [keys, setKeys] = useState<WorkspaceSshKey[] | null>(null);
  const toast = useToast();

  const loadKeys = useCallback(() => {
    listWorkspaceSshKeys().then(setKeys).catch(() => setKeys([]));
  }, []);

  useEffect(() => {
    getRuntimeSsh(workload.id)
      .then(setInfo)
      .catch((e) => setInfoError((e as Error).message));
    loadKeys();
  }, [workload.id, loadKeys]);

  const noKeys = keys !== null && keys.length === 0;

  return (
    <div className={cn(DIALOG_OVERLAY, "flex items-center justify-center p-4")}>
      <div className={cn(DIALOG_SURFACE, "w-full max-w-xl max-h-[85vh] flex flex-col")}>
        <div className="flex items-center gap-2 p-3 border-b">
          <KeyRound className="h-4 w-4 text-primary" />
          <span className="font-semibold">SSH — {workload.name}</span>
          <button onClick={onClose} className="ml-auto p-1 rounded hover:bg-secondary">
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 overflow-auto p-4 space-y-4 text-sm">
          {infoError && (
            <div className="rounded-md border border-status-error/40 bg-status-error/5 px-3 py-2 text-status-error">
              {infoError}
            </div>
          )}
          {!infoError && info === null && <p className="text-muted-foreground">Loading…</p>}

          {info && !info.keys_injected_for_owner && (
            <div className="rounded-md border border-status-warning/40 bg-status-warning/5 px-3 py-2 text-xs">
              Only the <strong>owner&apos;s</strong> SSH keys are authorized on this
              Workload for now — your keys won&apos;t open this one. Use the
              in-browser Terminal instead.
            </div>
          )}

          {info && (
            <>
              {noKeys && (
                <div className="rounded-md border border-primary/40 bg-primary/5 px-3 py-2 text-xs">
                  <strong>Add an SSH public key below to enable access.</strong>{" "}
                  Print yours with <code>cat ~/.ssh/id_ed25519.pub</code> (or
                  generate one: <code>ssh-keygen -t ed25519</code>).
                </div>
              )}

              <SnippetRow label="Connect" text={info.ssh_command} />
              <SnippetRow label="~/.ssh/config" text={info.ssh_config} pre />

              <div>
                <div className="text-xs uppercase tracking-wide text-muted-foreground mb-1">
                  VS Code Remote-SSH
                </div>
                <ol className="list-decimal ml-4 space-y-0.5 text-xs text-muted-foreground">
                  <li>Install the <em>Remote — SSH</em> extension.</li>
                  <li>Append the config block above to <code>~/.ssh/config</code>.</li>
                  <li>
                    Command palette → <em>Remote-SSH: Connect to Host…</em> →{" "}
                    <code>foundry-{workload.slug}</code>, then open{" "}
                    <code>/home/workspace</code>.
                  </li>
                </ol>
                <p className="text-xs text-muted-foreground mt-1">
                  The port stays the same across hibernate/resume. Your files
                  live on the Workload volume at <code>/home/workspace</code>.
                </p>
              </div>
            </>
          )}

          <SshKeysSection keys={keys} onChanged={loadKeys} toastError={toast.error} />
        </div>
      </div>
    </div>
  );
}

function SnippetRow({ label, text, pre }: { label: string; text: string; pre?: boolean }) {
  const copy = () => { navigator.clipboard?.writeText(text); };
  return (
    <div>
      <div className="flex items-center justify-between mb-1">
        <span className="text-xs uppercase tracking-wide text-muted-foreground">{label}</span>
        <button onClick={copy} className="text-xs text-primary hover:underline">Copy</button>
      </div>
      <pre className={`rounded border bg-background/60 p-3 text-xs overflow-auto font-mono ${pre ? "whitespace-pre" : "whitespace-pre-wrap"}`}>
        {text}
      </pre>
    </div>
  );
}
