"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Plus, Trash2, FileText, Server, Hammer, Settings } from "lucide-react";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Badge } from "@/components/ui/badge";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  adminBuildRuntime,
  adminDeleteRuntime,
  adminImportRuntime,
  adminListRuntimes,
  adminRuntimeBuildLogs,
} from "@/lib/api/compute";
import type { Runtime } from "@/types/compute";
import { RuntimeDetailDialog } from "./runtime-detail-dialog";
import { BuildProgressDialog } from "./build-progress-dialog";

const STATUS_CLASS: Record<Runtime["status"], string> = {
  ready: "bg-green-500/10 text-green-700 border-green-500/40 dark:text-green-400",
  building:
    "bg-blue-500/10 text-blue-700 border-blue-500/40 dark:text-blue-400 animate-pulse",
  failed: "bg-red-500/10 text-red-700 border-red-500/40 dark:text-red-400",
  disabled: "bg-muted text-muted-foreground",
};

type Mode = "import" | "build";

interface FormState {
  mode: Mode;
  name: string;
  description: string;
  source_image: string;
  dockerfile: string;
  app_port: string;
}

const emptyForm: FormState = {
  mode: "import",
  name: "",
  description: "",
  source_image: "",
  dockerfile: "FROM python:3.12-slim\n",
  app_port: "8080",
};

export function RuntimesPanel() {
  const [runtimes, setRuntimes] = useState<Runtime[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [form, setForm] = useState<FormState>(emptyForm);
  const [submitting, setSubmitting] = useState(false);
  const [logsRuntime, setLogsRuntime] = useState<Runtime | null>(null);
  const [logs, setLogs] = useState<{ status: string; logs: string } | null>(null);
  const [detailRuntime, setDetailRuntime] = useState<Runtime | null>(null);
  const [buildProgress, setBuildProgress] = useState<{
    id: string;
    name: string;
  } | null>(null);

  // Latest runtimes, kept in a ref so the poll loop can check `building`
  // without re-triggering the effect on every list update.
  const runtimesRef = useRef<Runtime[]>([]);
  runtimesRef.current = runtimes;

  const load = useCallback(async () => {
    setLoading(true);
    const r = await adminListRuntimes();
    setLoading(false);
    if (r.error) setError(r.error);
    else if (r.data) {
      setRuntimes(r.data);
      setError(null);
    }
  }, []);

  useEffect(() => {
    load();
    // Poll while anything is building so status transitions surface.
    const interval = setInterval(() => {
      if (runtimesRef.current.some((r) => r.status === "building")) load();
    }, 5000);
    return () => clearInterval(interval);
  }, [load]);

  function openCreate(mode: Mode) {
    setForm({ ...emptyForm, mode });
    setDialogOpen(true);
  }

  async function handleSubmit() {
    setSubmitting(true);
    const app_port = Number(form.app_port) || 8080;
    const r =
      form.mode === "import"
        ? await adminImportRuntime({
            name: form.name,
            description: form.description || null,
            source_image: form.source_image,
            app_port,
          })
        : await adminBuildRuntime({
            name: form.name,
            description: form.description || null,
            dockerfile: form.dockerfile,
            app_port,
          });
    setSubmitting(false);
    if (r.error) {
      setError(r.error);
      return;
    }
    setDialogOpen(false);
    load();
    if (r.data) {
      setBuildProgress({ id: r.data.id, name: r.data.name });
    }
  }

  async function handleDelete(runtime: Runtime) {
    if (!confirm(`Delete runtime "${runtime.name}"?`)) return;
    const r = await adminDeleteRuntime(runtime.id);
    if (r.error) setError(r.error);
    else load();
  }

  async function openLogs(runtime: Runtime) {
    setLogsRuntime(runtime);
    setLogs(null);
    const r = await adminRuntimeBuildLogs(runtime.id);
    if (r.error) {
      setLogs({ status: "error", logs: r.error });
    } else if (r.data) {
      setLogs(r.data);
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h3 className="text-lg font-semibold flex items-center gap-2">
          <Server className="h-4 w-4" /> Runtimes
        </h3>
        <div className="flex gap-2">
          <Button size="sm" variant="outline" onClick={() => openCreate("import")}>
            <Plus className="h-3.5 w-3.5 mr-1" /> Import image
          </Button>
          <Button size="sm" onClick={() => openCreate("build")}>
            <Hammer className="h-3.5 w-3.5 mr-1" /> Build from Dockerfile
          </Button>
        </div>
      </div>

      {error && (
        <div className="rounded-md bg-red-500/10 border border-red-500/40 p-3 text-sm text-red-700 dark:text-red-400">
          {error}
        </div>
      )}

      {loading ? (
        <div className="text-muted-foreground">Loading…</div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
          {runtimes.map((rt) => (
            <Card key={rt.id}>
              <CardHeader className="pb-2">
                <div className="flex items-start justify-between gap-2">
                  <CardTitle className="text-sm truncate">{rt.name}</CardTitle>
                  <Badge variant="outline" className={STATUS_CLASS[rt.status]}>
                    {rt.status}
                  </Badge>
                </div>
                {rt.description && (
                  <p className="text-xs text-muted-foreground mt-1 line-clamp-2">
                    {rt.description}
                  </p>
                )}
              </CardHeader>
              <CardContent className="space-y-2 text-xs">
                <div className="text-muted-foreground font-mono truncate">
                  {rt.image}
                </div>
                <div className="text-muted-foreground">
                  port <span className="font-mono">{rt.app_port}</span> ·{" "}
                  {rt.source_type}
                </div>
                {rt.active_version_number != null && (
                  <div className="text-muted-foreground">
                    active <span className="font-mono">v{rt.active_version_number}</span>
                    {rt.version_count ? (
                      <> · <span className="font-mono">{rt.version_count}</span> version
                        {rt.version_count === 1 ? "" : "s"}</>
                    ) : null}
                  </div>
                )}
                <div className="flex flex-wrap gap-1 pt-1">
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => setDetailRuntime(rt)}
                  >
                    <Settings className="h-3.5 w-3.5 mr-1" /> Manage
                  </Button>
                  {(rt.source_type !== "builtin" || rt.status === "failed") && (
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => openLogs(rt)}
                    >
                      <FileText className="h-3.5 w-3.5 mr-1" /> Logs
                    </Button>
                  )}
                  {rt.source_type !== "builtin" && (
                    <Button
                      size="sm"
                      variant="ghost"
                      className="text-red-600"
                      onClick={() => handleDelete(rt)}
                    >
                      <Trash2 className="h-3.5 w-3.5 mr-1" /> Delete
                    </Button>
                  )}
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      {/* Create dialog */}
      <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
        <DialogContent className="max-w-2xl">
          <DialogHeader>
            <DialogTitle>
              {form.mode === "import"
                ? "Import runtime image"
                : "Build runtime from Dockerfile"}
            </DialogTitle>
            <DialogDescription>
              {form.mode === "import"
                ? "Wrap an existing public image. Kaniko will re-tag and push into the in-cluster registry."
                : "Kaniko will build from this Dockerfile and push into the in-cluster registry."}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            <div className="space-y-1">
              <Label htmlFor="rt-name">Name</Label>
              <Input
                id="rt-name"
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="rt-desc">Description</Label>
              <Textarea
                id="rt-desc"
                rows={2}
                value={form.description}
                onChange={(e) =>
                  setForm({ ...form, description: e.target.value })
                }
              />
            </div>
            {form.mode === "import" ? (
              <div className="space-y-1">
                <Label htmlFor="rt-image">Source image</Label>
                <Input
                  id="rt-image"
                  placeholder="jupyter/scipy-notebook:latest"
                  value={form.source_image}
                  onChange={(e) =>
                    setForm({ ...form, source_image: e.target.value })
                  }
                />
              </div>
            ) : (
              <div className="space-y-1">
                <Label htmlFor="rt-dockerfile">Dockerfile</Label>
                <Textarea
                  id="rt-dockerfile"
                  rows={12}
                  className="font-mono text-xs"
                  value={form.dockerfile}
                  onChange={(e) =>
                    setForm({ ...form, dockerfile: e.target.value })
                  }
                />
              </div>
            )}
            <div className="space-y-1">
              <Label htmlFor="rt-port">App port</Label>
              <Input
                id="rt-port"
                type="number"
                value={form.app_port}
                onChange={(e) => setForm({ ...form, app_port: e.target.value })}
              />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setDialogOpen(false)}>
              Cancel
            </Button>
            <Button
              onClick={handleSubmit}
              disabled={
                submitting ||
                !form.name.trim() ||
                (form.mode === "import" && !form.source_image.trim()) ||
                (form.mode === "build" && !form.dockerfile.trim())
              }
            >
              {submitting ? "Submitting…" : "Submit build"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Logs dialog */}
      <Dialog
        open={logsRuntime !== null}
        onOpenChange={(open) => {
          if (!open) {
            setLogsRuntime(null);
            setLogs(null);
          }
        }}
      >
        <DialogContent className="max-w-3xl">
          <DialogHeader>
            <DialogTitle>
              Build logs — {logsRuntime?.name}
              {logs?.status && (
                <span className="ml-2 text-xs text-muted-foreground">
                  ({logs.status})
                </span>
              )}
            </DialogTitle>
          </DialogHeader>
          <pre className="font-mono text-xs bg-muted p-3 rounded-md max-h-[400px] overflow-auto whitespace-pre-wrap">
            {logs?.logs ?? "Loading…"}
          </pre>
        </DialogContent>
      </Dialog>

      <RuntimeDetailDialog
        runtime={detailRuntime}
        onClose={() => setDetailRuntime(null)}
        onRuntimeChanged={() => void load()}
      />

      <BuildProgressDialog
        runtimeId={buildProgress?.id ?? null}
        runtimeName={buildProgress?.name ?? ""}
        onClose={() => setBuildProgress(null)}
        onCompleted={() => void load()}
      />
    </div>
  );
}
