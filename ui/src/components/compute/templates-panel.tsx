"use client";

import { useCallback, useEffect, useState } from "react";
import { Plus, Trash2, Pencil, Layers } from "lucide-react";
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
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  adminCreateTemplate,
  adminDeleteTemplate,
  adminListGitRepos,
  adminListPackages,
  adminListRuntimes,
  adminListTemplates,
  adminUpdateTemplate,
} from "@/lib/api/compute";
import type {
  GitRepo,
  PackageBundle,
  Runtime,
  Template,
} from "@/types/compute";

const NONE_VALUE = "__none__";

interface FormState {
  id: string | null;
  name: string;
  description: string;
  runtime_id: string;
  package_id: string;
  git_repo_id: string;
  cpus: string;
  memory_mb: string;
  storage_gb: string;
}

const emptyForm: FormState = {
  id: null,
  name: "",
  description: "",
  runtime_id: "",
  package_id: NONE_VALUE,
  git_repo_id: NONE_VALUE,
  cpus: "1",
  memory_mb: "1024",
  storage_gb: "5",
};

export function TemplatesPanel() {
  const [templates, setTemplates] = useState<Template[]>([]);
  const [runtimes, setRuntimes] = useState<Runtime[]>([]);
  const [packages, setPackages] = useState<PackageBundle[]>([]);
  const [repos, setRepos] = useState<GitRepo[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [form, setForm] = useState<FormState>(emptyForm);
  const [submitting, setSubmitting] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    const [t, r, p, g] = await Promise.all([
      adminListTemplates(),
      adminListRuntimes(),
      adminListPackages(),
      adminListGitRepos(),
    ]);
    setLoading(false);
    if (t.error) setError(t.error);
    if (t.data) setTemplates(t.data);
    if (r.data) setRuntimes(r.data);
    if (p.data) setPackages(p.data);
    if (g.data) setRepos(g.data);
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  function openCreate() {
    setForm({
      ...emptyForm,
      runtime_id: runtimes.find((r) => r.status === "ready")?.id ?? "",
    });
    setDialogOpen(true);
  }

  function openEdit(t: Template) {
    setForm({
      id: t.id,
      name: t.name,
      description: t.description ?? "",
      runtime_id: t.runtime_id,
      package_id: t.package_id ?? NONE_VALUE,
      git_repo_id: t.git_repo_id ?? NONE_VALUE,
      cpus: String(t.cpus),
      memory_mb: String(t.memory_mb),
      storage_gb: String(t.storage_gb),
    });
    setDialogOpen(true);
  }

  async function handleSubmit() {
    setSubmitting(true);
    const payload = {
      name: form.name,
      description: form.description || null,
      runtime_id: form.runtime_id,
      package_id: form.package_id === NONE_VALUE ? null : form.package_id,
      git_repo_id: form.git_repo_id === NONE_VALUE ? null : form.git_repo_id,
      cpus: Number(form.cpus),
      memory_mb: Number(form.memory_mb),
      storage_gb: Number(form.storage_gb),
    };
    const r = form.id
      ? await adminUpdateTemplate(form.id, payload)
      : await adminCreateTemplate(payload);
    setSubmitting(false);
    if (r.error) {
      setError(r.error);
      return;
    }
    setDialogOpen(false);
    load();
  }

  async function handleDelete(t: Template) {
    if (!confirm(`Delete template "${t.name}"?`)) return;
    const r = await adminDeleteTemplate(t.id);
    if (r.error) setError(r.error);
    else load();
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h3 className="text-lg font-semibold flex items-center gap-2">
          <Layers className="h-4 w-4" /> Templates
        </h3>
        <Button size="sm" onClick={openCreate} disabled={runtimes.length === 0}>
          <Plus className="h-3.5 w-3.5 mr-1" /> New template
        </Button>
      </div>

      {error && (
        <div className="rounded-md bg-red-500/10 border border-red-500/40 p-3 text-sm text-red-700 dark:text-red-400">
          {error}
        </div>
      )}

      {loading ? (
        <div className="text-muted-foreground">Loading…</div>
      ) : templates.length === 0 ? (
        <div className="text-center py-12 border-2 border-dashed rounded-lg text-muted-foreground text-sm">
          No templates yet. Templates let users launch preset workspaces in one click.
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
          {templates.map((t) => (
            <Card key={t.id}>
              <CardHeader className="pb-2">
                <CardTitle className="text-sm truncate">{t.name}</CardTitle>
              </CardHeader>
              <CardContent className="space-y-2 text-xs">
                {t.description && (
                  <p className="text-muted-foreground line-clamp-2">
                    {t.description}
                  </p>
                )}
                <div className="text-muted-foreground">
                  <span className="font-medium text-foreground">
                    {t.runtime_name}
                  </span>
                  {t.package_name && (
                    <span> · pkg {t.package_name}</span>
                  )}
                  {t.git_repo_name && (
                    <span> · repo {t.git_repo_name}</span>
                  )}
                </div>
                <div className="text-muted-foreground">
                  {t.cpus} CPU · {Math.round((t.memory_mb / 1024) * 10) / 10} GiB
                  RAM · {t.storage_gb} GiB disk
                </div>
                <div className="flex gap-1 pt-1">
                  <Button size="sm" variant="ghost" onClick={() => openEdit(t)}>
                    <Pencil className="h-3.5 w-3.5 mr-1" /> Edit
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    className="text-red-600"
                    onClick={() => handleDelete(t)}
                  >
                    <Trash2 className="h-3.5 w-3.5 mr-1" /> Delete
                  </Button>
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
        <DialogContent className="max-w-lg">
          <DialogHeader>
            <DialogTitle>
              {form.id ? "Edit template" : "New template"}
            </DialogTitle>
          </DialogHeader>
          <div className="space-y-3">
            <div className="space-y-1">
              <Label htmlFor="t-name">Name</Label>
              <Input
                id="t-name"
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="t-desc">Description</Label>
              <Textarea
                id="t-desc"
                rows={2}
                value={form.description}
                onChange={(e) =>
                  setForm({ ...form, description: e.target.value })
                }
              />
            </div>
            <div className="space-y-1">
              <Label>Runtime</Label>
              <Select
                value={form.runtime_id}
                onValueChange={(v) => setForm({ ...form, runtime_id: v })}
              >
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
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1">
                <Label>Package</Label>
                <Select
                  value={form.package_id}
                  onValueChange={(v) => setForm({ ...form, package_id: v })}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={NONE_VALUE}>None</SelectItem>
                    {packages.map((p) => (
                      <SelectItem key={p.id} value={p.id}>
                        {p.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1">
                <Label>Git repo</Label>
                <Select
                  value={form.git_repo_id}
                  onValueChange={(v) => setForm({ ...form, git_repo_id: v })}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={NONE_VALUE}>None</SelectItem>
                    {repos.map((r) => (
                      <SelectItem key={r.id} value={r.id}>
                        {r.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            </div>
            <div className="grid grid-cols-3 gap-3">
              <div className="space-y-1">
                <Label htmlFor="t-cpu">CPUs</Label>
                <Input
                  id="t-cpu"
                  type="number"
                  step="0.5"
                  value={form.cpus}
                  onChange={(e) => setForm({ ...form, cpus: e.target.value })}
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="t-mem">Memory (MiB)</Label>
                <Input
                  id="t-mem"
                  type="number"
                  step="256"
                  value={form.memory_mb}
                  onChange={(e) =>
                    setForm({ ...form, memory_mb: e.target.value })
                  }
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="t-storage">Storage (GiB)</Label>
                <Input
                  id="t-storage"
                  type="number"
                  value={form.storage_gb}
                  onChange={(e) =>
                    setForm({ ...form, storage_gb: e.target.value })
                  }
                />
              </div>
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setDialogOpen(false)}>
              Cancel
            </Button>
            <Button
              onClick={handleSubmit}
              disabled={submitting || !form.name.trim() || !form.runtime_id}
            >
              {submitting ? "Saving…" : "Save"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
