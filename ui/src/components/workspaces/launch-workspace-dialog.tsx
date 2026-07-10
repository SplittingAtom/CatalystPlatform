"use client";

import { useEffect, useState } from "react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import {
  adminListRuntimeVersions,
  createWorkspace,
  listAvailableGitRepos,
  listAvailablePackages,
} from "@/lib/api/compute";
import type {
  ComputeBuild,
  GitRepo,
  PackageBundle,
  Runtime,
  Workspace,
} from "@/types/compute";

interface Props {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onLaunched: (workspace: Workspace) => void;
  runtimes: Runtime[];
}

export function LaunchWorkspaceDialog({
  open,
  onOpenChange,
  onLaunched,
  runtimes,
}: Props) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [runtimeId, setRuntimeId] = useState<string>("");
  const [versions, setVersions] = useState<ComputeBuild[]>([]);
  const [versionId, setVersionId] = useState<string>("active");
  const [loadingVersions, setLoadingVersions] = useState(false);
  const [packages, setPackages] = useState<PackageBundle[]>([]);
  const [packageId, setPackageId] = useState<string>("__none__");
  const [gitRepos, setGitRepos] = useState<GitRepo[]>([]);
  const [gitRepoId, setGitRepoId] = useState<string>("__none__");
  const [cpus, setCpus] = useState("1");
  const [memoryMb, setMemoryMb] = useState("1024");
  const [storageGb, setStorageGb] = useState("5");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Pick a sensible default runtime the first time runtimes arrive.
  useEffect(() => {
    if (!runtimeId && runtimes.length > 0) {
      const jupyter = runtimes.find((r) => r.slug === "jupyterlab");
      setRuntimeId(jupyter?.id ?? runtimes[0].id);
    }
  }, [runtimes, runtimeId]);

  // Lazy-load packages and git repos when the dialog opens so the launch
  // experience doesn't pay the cost on every app mount.
  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    (async () => {
      const [p, g] = await Promise.all([
        listAvailablePackages(),
        listAvailableGitRepos(),
      ]);
      if (cancelled) return;
      if (p.data) setPackages(p.data);
      if (g.data) setGitRepos(g.data);
    })();
    return () => {
      cancelled = true;
    };
  }, [open]);

  // When the runtime changes, pull its version history for the picker.
  useEffect(() => {
    if (!runtimeId) {
      setVersions([]);
      setVersionId("active");
      return;
    }
    let cancelled = false;
    (async () => {
      setLoadingVersions(true);
      const r = await adminListRuntimeVersions(runtimeId, 25);
      if (cancelled) return;
      setLoadingVersions(false);
      if (r.data) {
        setVersions(r.data.filter((v) => v.status === "complete"));
      } else {
        setVersions([]);
      }
      setVersionId("active");
    })();
    return () => {
      cancelled = true;
    };
  }, [runtimeId]);

  function reset() {
    setName("");
    setDescription("");
    setRuntimeId("");
    setVersions([]);
    setVersionId("active");
    setPackageId("__none__");
    setGitRepoId("__none__");
    setCpus("1");
    setMemoryMb("1024");
    setStorageGb("5");
    setError(null);
  }

  async function handleSubmit() {
    setSubmitting(true);
    setError(null);
    const r = await createWorkspace({
      name,
      description: description || null,
      runtime_id: runtimeId,
      runtime_version_id: versionId === "active" ? null : versionId,
      package_id: packageId === "__none__" ? null : packageId,
      git_repo_id: gitRepoId === "__none__" ? null : gitRepoId,
      cpus: Number(cpus),
      memory_mb: Number(memoryMb),
      storage_gb: Number(storageGb),
    });
    setSubmitting(false);
    if (r.error) {
      setError(r.error);
      return;
    }
    if (r.data) {
      onLaunched(r.data);
      reset();
      onOpenChange(false);
    }
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) reset();
        onOpenChange(next);
      }}
    >
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Launch workspace</DialogTitle>
          <DialogDescription>
            Provision a new developer workspace in its own Kubernetes namespace.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-3">
          <div className="space-y-1">
            <Label htmlFor="ws-name">Name</Label>
            <Input
              id="ws-name"
              placeholder="My analysis workspace"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </div>

          <div className="space-y-1">
            <Label htmlFor="ws-description">Description (optional)</Label>
            <Textarea
              id="ws-description"
              rows={2}
              placeholder="What this workspace is for"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          </div>

          <div className="space-y-1">
            <Label>Runtime</Label>
            <Select value={runtimeId} onValueChange={setRuntimeId}>
              <SelectTrigger>
                <SelectValue placeholder="Pick a runtime" />
              </SelectTrigger>
              <SelectContent>
                {runtimes
                  .filter((r) => r.status === "ready")
                  .map((r) => (
                    <SelectItem key={r.id} value={r.id}>
                      {r.name}
                    </SelectItem>
                  ))}
              </SelectContent>
            </Select>
          </div>

          <div className="space-y-1">
            <Label>Package (optional)</Label>
            <Select value={packageId} onValueChange={setPackageId}>
              <SelectTrigger>
                <SelectValue placeholder="None" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="__none__">None</SelectItem>
                {packages.map((p) => (
                  <SelectItem key={p.id} value={p.id}>
                    {p.name}
                    <span className="ml-2 text-xs text-muted-foreground">
                      ({p.requirements.length} lib
                      {p.requirements.length === 1 ? "" : "s"})
                    </span>
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <p className="text-xs text-muted-foreground">
              Libraries are installed with <code className="font-mono">uv</code>{" "}
              before the workspace starts.
            </p>
          </div>

          <div className="space-y-1">
            <Label>Git repo (optional)</Label>
            <Select value={gitRepoId} onValueChange={setGitRepoId}>
              <SelectTrigger>
                <SelectValue placeholder="None" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="__none__">None</SelectItem>
                {gitRepos.map((g) => (
                  <SelectItem key={g.id} value={g.id}>
                    {g.name}
                    <span className="ml-2 text-xs text-muted-foreground">
                      ({g.branch})
                    </span>
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <p className="text-xs text-muted-foreground">
              Contents are cloned directly into the home directory (no
              subfolder).
            </p>
          </div>

          <div className="space-y-1">
            <Label>Version</Label>
            <Select value={versionId} onValueChange={setVersionId}>
              <SelectTrigger>
                <SelectValue
                  placeholder={
                    loadingVersions ? "Loading…" : "Active (default)"
                  }
                />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="active">Active (default)</SelectItem>
                {versions.map((v) => (
                  <SelectItem key={v.id} value={v.id}>
                    v{v.version_number ?? "?"}
                    {v.image_tag ? ` · ${v.image_tag}` : ""}
                    {v.note ? ` — ${v.note}` : ""}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <p className="text-xs text-muted-foreground">
              Leave as <span className="font-medium">Active</span> to use the
              runtime&apos;s current default build.
            </p>
          </div>

          <div className="grid grid-cols-3 gap-3">
            <div className="space-y-1">
              <Label htmlFor="ws-cpus">CPUs</Label>
              <Input
                id="ws-cpus"
                type="number"
                min="0.5"
                step="0.5"
                value={cpus}
                onChange={(e) => setCpus(e.target.value)}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="ws-mem">Memory (MiB)</Label>
              <Input
                id="ws-mem"
                type="number"
                min="256"
                step="256"
                value={memoryMb}
                onChange={(e) => setMemoryMb(e.target.value)}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="ws-storage">Storage (GiB)</Label>
              <Input
                id="ws-storage"
                type="number"
                min="1"
                step="1"
                value={storageGb}
                onChange={(e) => setStorageGb(e.target.value)}
              />
            </div>
          </div>

          {error && (
            <div className="text-sm text-red-600 dark:text-red-400">{error}</div>
          )}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            onClick={handleSubmit}
            disabled={submitting || !name.trim() || !runtimeId}
          >
            {submitting ? "Launching…" : "Launch"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
