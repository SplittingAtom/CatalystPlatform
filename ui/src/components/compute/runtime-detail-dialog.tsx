"use client";

import { useCallback, useEffect, useState } from "react";
import {
  CheckCircle2,
  Hammer,
  Loader2,
  RefreshCw,
  Save,
  Star,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  adminActivateRuntimeVersion,
  adminGetRuntimeDockerfile,
  adminListRuntimeVersions,
  adminPutRuntimeDockerfile,
  adminRebuildRuntimeVersion,
} from "@/lib/api/compute";
import type { ComputeBuild, Runtime } from "@/types/compute";
import { BuildProgressDialog } from "./build-progress-dialog";

interface RuntimeDetailDialogProps {
  runtime: Runtime | null;
  onClose: () => void;
  onRuntimeChanged: () => void;
}

const BUILD_STATUS_CLASS: Record<string, string> = {
  complete: "bg-green-500/10 text-green-700 border-green-500/40",
  building: "bg-blue-500/10 text-blue-700 border-blue-500/40 animate-pulse",
  pending: "bg-slate-500/10 text-slate-700 border-slate-500/40",
  failed: "bg-red-500/10 text-red-700 border-red-500/40",
};

function formatTimestamp(value?: string | null): string {
  if (!value) return "—";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleString();
}

export function RuntimeDetailDialog({
  runtime,
  onClose,
  onRuntimeChanged,
}: RuntimeDetailDialogProps) {
  const [tab, setTab] = useState<"overview" | "dockerfile" | "versions">(
    "overview",
  );
  const [dockerfile, setDockerfile] = useState("");
  const [dockerfileNote, setDockerfileNote] = useState("");
  const [dockerfileDirty, setDockerfileDirty] = useState(false);
  const [savingDockerfile, setSavingDockerfile] = useState(false);

  const [versions, setVersions] = useState<ComputeBuild[]>([]);
  const [loadingVersions, setLoadingVersions] = useState(false);
  const [busyVersionId, setBusyVersionId] = useState<string | null>(null);

  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [buildProgressRuntimeId, setBuildProgressRuntimeId] = useState<
    string | null
  >(null);

  const open = runtime !== null;

  const loadDockerfile = useCallback(async () => {
    if (!runtime) return;
    const r = await adminGetRuntimeDockerfile(runtime.id);
    if (r.error) {
      setError(r.error);
      return;
    }
    setDockerfile(r.data?.dockerfile ?? "");
    setDockerfileDirty(false);
  }, [runtime]);

  const loadVersions = useCallback(async () => {
    if (!runtime) return;
    setLoadingVersions(true);
    const r = await adminListRuntimeVersions(runtime.id, 100);
    setLoadingVersions(false);
    if (r.error) {
      setError(r.error);
      return;
    }
    setVersions(r.data ?? []);
  }, [runtime]);

  useEffect(() => {
    if (runtime) {
      setTab("overview");
      setError(null);
      setSuccess(null);
      setDockerfileDirty(false);
      setDockerfileNote("");
      loadDockerfile();
      loadVersions();
    }
  }, [runtime, loadDockerfile, loadVersions]);

  // Re-poll versions while anything is building
  useEffect(() => {
    if (!runtime) return;
    const anyBuilding = versions.some(
      (v) => v.status === "pending" || v.status === "building",
    );
    if (!anyBuilding) return;
    const timer = setInterval(() => loadVersions(), 5000);
    return () => clearInterval(timer);
  }, [runtime, versions, loadVersions]);

  const handleSaveDockerfile = async (rebuild: boolean) => {
    if (!runtime) return;
    setSavingDockerfile(true);
    setError(null);
    setSuccess(null);
    const r = await adminPutRuntimeDockerfile(runtime.id, {
      dockerfile,
      rebuild,
      note: dockerfileNote || undefined,
    });
    setSavingDockerfile(false);
    if (r.error) {
      setError(r.error);
      return;
    }
    setSuccess(
      rebuild
        ? "Dockerfile saved. A new version build is in progress."
        : "Dockerfile saved.",
    );
    setDockerfileDirty(false);
    setDockerfileNote("");
    onRuntimeChanged();
    await loadVersions();
    if (rebuild && runtime) {
      setBuildProgressRuntimeId(runtime.id);
    }
  };

  const handleActivate = async (buildId: string) => {
    if (!runtime) return;
    setBusyVersionId(buildId);
    setError(null);
    const r = await adminActivateRuntimeVersion(runtime.id, buildId);
    setBusyVersionId(null);
    if (r.error) {
      setError(r.error);
      return;
    }
    setSuccess("Version activated — new workspaces will use this image.");
    onRuntimeChanged();
    await loadVersions();
  };

  const handleRebuild = async (buildId: string) => {
    if (!runtime) return;
    setBusyVersionId(buildId);
    setError(null);
    const r = await adminRebuildRuntimeVersion(runtime.id, buildId);
    setBusyVersionId(null);
    if (r.error) {
      setError(r.error);
      return;
    }
    setSuccess("Rebuild started.");
    onRuntimeChanged();
    await loadVersions();
    setBuildProgressRuntimeId(runtime.id);
  };

  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="sm:max-w-none w-[min(96vw,1200px)] max-h-[92vh] overflow-hidden flex flex-col">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-3">
            {runtime?.name || "Runtime"}
            {runtime && (
              <Badge variant="outline" className="font-mono text-[10px]">
                {runtime.slug}
              </Badge>
            )}
            {runtime?.active_version_number != null && (
              <Badge variant="secondary" className="text-xs">
                active: v{runtime.active_version_number}
              </Badge>
            )}
          </DialogTitle>
          <DialogDescription>
            Edit this runtime&apos;s Dockerfile, trigger new builds, and pick
            which version is used to start workspaces.
          </DialogDescription>
        </DialogHeader>

        {error && (
          <Alert variant="destructive">
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}
        {success && (
          <Alert>
            <AlertDescription>{success}</AlertDescription>
          </Alert>
        )}

        <Tabs
          value={tab}
          onValueChange={(v) => setTab(v as "overview" | "dockerfile" | "versions")}
          className="flex-1 min-h-0 flex flex-col"
        >
          <TabsList>
            <TabsTrigger value="overview">Overview</TabsTrigger>
            <TabsTrigger value="dockerfile">Dockerfile</TabsTrigger>
            <TabsTrigger value="versions">
              Versions
              {runtime?.version_count ? (
                <span className="ml-1 text-xs text-muted-foreground">
                  ({runtime.version_count})
                </span>
              ) : null}
            </TabsTrigger>
          </TabsList>

          <TabsContent value="overview" className="flex-1 overflow-auto pt-2">
            {runtime && (
              <div className="grid gap-3 text-sm">
                <InfoRow label="Name" value={runtime.name} />
                <InfoRow label="Description" value={runtime.description ?? "—"} />
                <InfoRow
                  label="Current image"
                  value={<code className="font-mono text-xs">{runtime.image}</code>}
                />
                <InfoRow
                  label="App port"
                  value={<code className="font-mono text-xs">{runtime.app_port}</code>}
                />
                <InfoRow label="Source" value={runtime.source_type} />
                <InfoRow label="Status" value={runtime.status} />
                <InfoRow
                  label="Active version"
                  value={
                    runtime.active_version_number != null
                      ? `v${runtime.active_version_number}${
                          runtime.active_image_tag
                            ? ` (${runtime.active_image_tag})`
                            : ""
                        }`
                      : "— (no successful build yet)"
                  }
                />
                <InfoRow
                  label="Total versions"
                  value={String(runtime.version_count ?? 0)}
                />
                <InfoRow label="Updated" value={formatTimestamp(runtime.updated_at)} />
              </div>
            )}
          </TabsContent>

          <TabsContent
            value="dockerfile"
            className="flex-1 min-h-0 flex flex-col pt-2"
          >
            <div className="flex-1 min-h-0 flex flex-col space-y-2">
              <Textarea
                rows={20}
                className="font-mono text-xs flex-1 min-h-[240px]"
                value={dockerfile}
                onChange={(e) => {
                  setDockerfile(e.target.value);
                  setDockerfileDirty(true);
                }}
                placeholder="# paste the Dockerfile for this runtime"
              />
              <div className="space-y-1">
                <Label htmlFor="rt-build-note" className="text-xs">
                  Build note (optional)
                </Label>
                <Input
                  id="rt-build-note"
                  placeholder="e.g. pin pandas 2.2 + add duckdb"
                  value={dockerfileNote}
                  onChange={(e) => setDockerfileNote(e.target.value)}
                />
              </div>
              <div className="flex items-center gap-2">
                <Button
                  variant="outline"
                  onClick={() => void handleSaveDockerfile(false)}
                  disabled={savingDockerfile || !dockerfileDirty}
                  size="sm"
                >
                  {savingDockerfile ? (
                    <Loader2 className="h-3.5 w-3.5 mr-1 animate-spin" />
                  ) : (
                    <Save className="h-3.5 w-3.5 mr-1" />
                  )}
                  Save only
                </Button>
                <Button
                  onClick={() => void handleSaveDockerfile(true)}
                  disabled={savingDockerfile || dockerfile.trim().length === 0}
                  size="sm"
                >
                  {savingDockerfile ? (
                    <Loader2 className="h-3.5 w-3.5 mr-1 animate-spin" />
                  ) : (
                    <Hammer className="h-3.5 w-3.5 mr-1" />
                  )}
                  Save &amp; Build new version
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={loadDockerfile}
                  disabled={savingDockerfile}
                >
                  <RefreshCw className="h-3.5 w-3.5 mr-1" />
                  Revert
                </Button>
              </div>
            </div>
          </TabsContent>

          <TabsContent
            value="versions"
            className="flex-1 min-h-0 flex flex-col pt-2"
          >
            <div className="flex items-center justify-between mb-2">
              <div className="text-xs text-muted-foreground">
                Latest versions first. The active version is what new workspaces
                use.
              </div>
              <Button
                size="sm"
                variant="ghost"
                onClick={loadVersions}
                disabled={loadingVersions}
              >
                <RefreshCw
                  className={`h-3.5 w-3.5 mr-1 ${
                    loadingVersions ? "animate-spin" : ""
                  }`}
                />
                Refresh
              </Button>
            </div>

            <div className="flex-1 min-h-0 border rounded-md overflow-y-auto divide-y">
              {versions.length === 0 ? (
                <div className="text-center text-sm text-muted-foreground py-8">
                  {loadingVersions ? "Loading…" : "No builds yet."}
                </div>
              ) : (
                versions.map((v) => {
                  const busy = busyVersionId === v.id;
                  const canActivate = v.status === "complete" && !v.is_active;
                  const canRebuild = !!v.dockerfile;
                  return (
                    <div
                      key={v.id}
                      className="flex items-start gap-3 px-3 py-2"
                    >
                      <div className="pt-1">
                        {v.is_active ? (
                          <CheckCircle2
                            className="h-5 w-5 text-green-600"
                            aria-label="Active version"
                          />
                        ) : (
                          <Star
                            className="h-5 w-5 text-muted-foreground/40"
                            aria-label="Not active"
                          />
                        )}
                      </div>
                      <div className="flex-1 min-w-0 space-y-1">
                        <div className="flex items-center gap-2 flex-wrap">
                          <span className="font-mono text-sm font-medium">
                            v{v.version_number ?? "?"}
                          </span>
                          <Badge
                            variant="outline"
                            className={`text-xs ${
                              BUILD_STATUS_CLASS[v.status] ?? ""
                            }`}
                          >
                            {v.status}
                          </Badge>
                          {v.is_active && (
                            <Badge variant="secondary" className="text-xs">
                              active
                            </Badge>
                          )}
                          {v.image_tag && (
                            <span className="text-xs font-mono text-muted-foreground">
                              :{v.image_tag}
                            </span>
                          )}
                          <span className="text-xs text-muted-foreground ml-auto">
                            {formatTimestamp(v.started_at)}
                          </span>
                        </div>
                        {v.note && (
                          <div className="text-xs italic text-muted-foreground">
                            {v.note}
                          </div>
                        )}
                        <div className="flex gap-1">
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() => void handleActivate(v.id)}
                            disabled={!canActivate || busy}
                          >
                            {busy ? (
                              <Loader2 className="h-3 w-3 mr-1 animate-spin" />
                            ) : (
                              <Star className="h-3 w-3 mr-1" />
                            )}
                            Set Active
                          </Button>
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={() => void handleRebuild(v.id)}
                            disabled={!canRebuild || busy}
                          >
                            <Hammer className="h-3 w-3 mr-1" />
                            Rebuild
                          </Button>
                        </div>
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </TabsContent>
        </Tabs>

        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            Close
          </Button>
        </DialogFooter>
      </DialogContent>

      <BuildProgressDialog
        runtimeId={buildProgressRuntimeId}
        runtimeName={runtime?.name ?? ""}
        onClose={() => setBuildProgressRuntimeId(null)}
        onCompleted={() => {
          void loadVersions();
          onRuntimeChanged();
        }}
      />
    </Dialog>
  );
}

function InfoRow({
  label,
  value,
}: {
  label: string;
  value: React.ReactNode;
}) {
  return (
    <div className="grid grid-cols-[180px_1fr] gap-2 items-start">
      <div className="text-xs font-medium text-muted-foreground">{label}</div>
      <div className="text-sm">{value}</div>
    </div>
  );
}
