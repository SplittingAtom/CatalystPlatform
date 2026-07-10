"use client";

import { useState } from "react";
import { ExternalLink, Play, Square, Trash2, Lock, Terminal, FolderOpen } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import {
  deleteWorkspace,
  getWorkspaceOpenUrl,
  startWorkspace,
  stopWorkspace,
} from "@/lib/api/compute";
import type { Workspace } from "@/types/compute";
import { WorkspaceStatusBadge } from "./workspace-status-badge";
import { WorkspaceFileBrowser } from "./workspace-file-browser";
import { WorkspaceTerminalDialog } from "./workspace-terminal-dialog";

interface Props {
  workspace: Workspace;
  onChange: () => void;
}

export function WorkspaceCard({ workspace: ws, onChange }: Props) {
  const [busy, setBusy] = useState<null | "start" | "stop" | "delete">(null);
  const [error, setError] = useState<string | null>(null);
  const [terminalOpen, setTerminalOpen] = useState(false);
  const [filesOpen, setFilesOpen] = useState(false);

  async function handleStart() {
    setBusy("start");
    setError(null);
    const r = await startWorkspace(ws.id);
    setBusy(null);
    if (r.error) setError(r.error);
    else onChange();
  }

  async function handleStop() {
    setBusy("stop");
    setError(null);
    const r = await stopWorkspace(ws.id);
    setBusy(null);
    if (r.error) setError(r.error);
    else onChange();
  }

  async function handleDelete() {
    setBusy("delete");
    setError(null);
    const r = await deleteWorkspace(ws.id);
    setBusy(null);
    if (r.error) setError(r.error);
    else onChange();
  }

  const isReady = ws.status === "ready";
  const isStopped = ws.status === "stopped" || ws.status === "error";
  const isTransitioning =
    ws.status === "provisioning" ||
    ws.status === "starting" ||
    ws.status === "stopping" ||
    ws.status === "terminating";

  const canAdmin = ws.effective_access === "admin";
  const canEdit =
    ws.effective_access === "admin" || ws.effective_access === "editor";

  return (
    <Card>
      <CardHeader className="pb-2">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <CardTitle className="truncate text-base">
              {ws.name}
              {ws.locked && (
                <Lock className="inline h-3 w-3 ml-2 text-muted-foreground" />
              )}
            </CardTitle>
            <p className="text-xs text-muted-foreground mt-0.5 truncate">
              {ws.runtime_name ?? ws.runtime_slug ?? "—"}
              {ws.package_name && ` · ${ws.package_name}`}
            </p>
          </div>
          <WorkspaceStatusBadge
            status={ws.status}
            phase={ws.provision_phase ?? undefined}
          />
        </div>
      </CardHeader>
      <CardContent className="pt-2 space-y-3">
        <div className="grid grid-cols-3 gap-2 text-xs text-muted-foreground">
          <div>
            <div className="text-foreground font-medium">{ws.cpus}</div>
            <div>CPU</div>
          </div>
          <div>
            <div className="text-foreground font-medium">
              {Math.round(ws.memory_mb / 1024 * 10) / 10} GiB
            </div>
            <div>Memory</div>
          </div>
          <div>
            <div className="text-foreground font-medium">{ws.storage_gb} GiB</div>
            <div>Storage</div>
          </div>
        </div>

        {ws.status_message && (
          <div className="text-xs text-muted-foreground italic">
            {ws.status_message}
          </div>
        )}

        {error && (
          <div className="text-xs text-red-600 dark:text-red-400">{error}</div>
        )}

        <div className="flex flex-wrap gap-2">
          {isReady && ws.workspace_url && (
            <Button
              size="sm"
              variant="default"
              onClick={async () => {
                // Ask the API for the canonical open URL — for runtimes with
                // URL-based auth (Jupyter), this already includes the token
                // so the user never sees a login form. Fall back to the bare
                // ingress URL if the lookup fails.
                const r = await getWorkspaceOpenUrl(ws.id);
                const url = r.data?.url ?? ws.workspace_url!;
                window.open(url, "_blank", "noopener");
              }}
            >
              <ExternalLink className="h-3.5 w-3.5 mr-1" /> Open
            </Button>
          )}
          {isReady && canEdit && (
            <Button
              size="sm"
              variant="outline"
              onClick={() => setTerminalOpen(true)}
            >
              <Terminal className="h-3.5 w-3.5 mr-1" /> Terminal
            </Button>
          )}
          {isReady && (
            <Button
              size="sm"
              variant="outline"
              onClick={() => setFilesOpen(true)}
            >
              <FolderOpen className="h-3.5 w-3.5 mr-1" /> Files
            </Button>
          )}
          {isStopped && canEdit && (
            <Button
              size="sm"
              variant="outline"
              onClick={handleStart}
              disabled={busy !== null}
            >
              <Play className="h-3.5 w-3.5 mr-1" /> Start
            </Button>
          )}
          {isReady && canEdit && !ws.locked && (
            <Button
              size="sm"
              variant="outline"
              onClick={handleStop}
              disabled={busy !== null}
            >
              <Square className="h-3.5 w-3.5 mr-1" /> Stop
            </Button>
          )}
          {canAdmin && !ws.locked && ws.status !== "terminating" && (
            <AlertDialog>
              <AlertDialogTrigger asChild>
                <Button
                  size="sm"
                  variant="ghost"
                  className="text-red-600 hover:text-red-700 dark:text-red-400"
                  disabled={busy !== null || isTransitioning}
                >
                  <Trash2 className="h-3.5 w-3.5 mr-1" /> Delete
                </Button>
              </AlertDialogTrigger>
              <AlertDialogContent>
                <AlertDialogHeader>
                  <AlertDialogTitle>Delete workspace?</AlertDialogTitle>
                  <AlertDialogDescription>
                    This permanently deletes <b>{ws.name}</b> and all data in
                    its persistent volume. This cannot be undone.
                  </AlertDialogDescription>
                </AlertDialogHeader>
                <AlertDialogFooter>
                  <AlertDialogCancel>Cancel</AlertDialogCancel>
                  <AlertDialogAction
                    onClick={handleDelete}
                    className="bg-red-600 hover:bg-red-700"
                  >
                    Delete
                  </AlertDialogAction>
                </AlertDialogFooter>
              </AlertDialogContent>
            </AlertDialog>
          )}
        </div>
      </CardContent>
      <WorkspaceTerminalDialog
        workspaceId={ws.id}
        workspaceName={ws.name}
        open={terminalOpen}
        onOpenChange={setTerminalOpen}
      />
      <WorkspaceFileBrowser
        workspaceId={ws.id}
        workspaceName={ws.name}
        open={filesOpen}
        onOpenChange={setFilesOpen}
      />
    </Card>
  );
}
