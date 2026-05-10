"use client";

import { useCallback, useEffect, useState } from "react";
import { Plus, Trash2, Pencil, GitBranch } from "lucide-react";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  adminCreateGitRepo,
  adminDeleteGitRepo,
  adminListGitRepos,
  adminUpdateGitRepo,
} from "@/lib/api/compute";
import type { GitRepo } from "@/types/compute";

interface FormState {
  id: string | null;
  name: string;
  url: string;
  branch: string;
  credentials: string;
}

const emptyForm: FormState = {
  id: null,
  name: "",
  url: "",
  branch: "main",
  credentials: "",
};

export function GitReposPanel() {
  const [repos, setRepos] = useState<GitRepo[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [form, setForm] = useState<FormState>(emptyForm);
  const [submitting, setSubmitting] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    const r = await adminListGitRepos();
    setLoading(false);
    if (r.error) setError(r.error);
    else if (r.data) {
      setRepos(r.data);
      setError(null);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  function openCreate() {
    setForm(emptyForm);
    setDialogOpen(true);
  }

  function openEdit(repo: GitRepo) {
    setForm({
      id: repo.id,
      name: repo.name,
      url: repo.url,
      branch: repo.branch,
      credentials: repo.credentials_secret_ref ?? "",
    });
    setDialogOpen(true);
  }

  async function handleSubmit() {
    setSubmitting(true);
    const payload = {
      name: form.name,
      url: form.url,
      branch: form.branch || "main",
      credentials_secret_ref: form.credentials || null,
    };
    const r = form.id
      ? await adminUpdateGitRepo(form.id, payload)
      : await adminCreateGitRepo(payload);
    setSubmitting(false);
    if (r.error) {
      setError(r.error);
      return;
    }
    setDialogOpen(false);
    load();
  }

  async function handleDelete(repo: GitRepo) {
    if (!confirm(`Delete git repo "${repo.name}"?`)) return;
    const r = await adminDeleteGitRepo(repo.id);
    if (r.error) setError(r.error);
    else load();
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h3 className="text-lg font-semibold flex items-center gap-2">
          <GitBranch className="h-4 w-4" /> Git repos
        </h3>
        <Button size="sm" onClick={openCreate}>
          <Plus className="h-3.5 w-3.5 mr-1" /> New repo
        </Button>
      </div>

      {error && (
        <div className="rounded-md bg-red-500/10 border border-red-500/40 p-3 text-sm text-red-700 dark:text-red-400">
          {error}
        </div>
      )}

      {loading ? (
        <div className="text-muted-foreground">Loading…</div>
      ) : repos.length === 0 ? (
        <div className="text-center py-12 border-2 border-dashed rounded-lg text-muted-foreground text-sm">
          No git repos. Add one so workspaces can clone it on startup.
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
          {repos.map((repo) => (
            <Card key={repo.id}>
              <CardHeader className="pb-2">
                <CardTitle className="text-sm truncate">{repo.name}</CardTitle>
              </CardHeader>
              <CardContent className="space-y-2 text-xs">
                <div className="truncate font-mono text-muted-foreground">
                  {repo.url}
                </div>
                <div className="text-muted-foreground">
                  branch <span className="font-mono">{repo.branch}</span>
                  {repo.credentials_secret_ref && (
                    <span className="ml-2">· auth via {repo.credentials_secret_ref}</span>
                  )}
                </div>
                <div className="flex gap-1 pt-1">
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => openEdit(repo)}
                  >
                    <Pencil className="h-3.5 w-3.5 mr-1" /> Edit
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    className="text-red-600"
                    onClick={() => handleDelete(repo)}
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
        <DialogContent>
          <DialogHeader>
            <DialogTitle>
              {form.id ? "Edit git repo" : "Add git repo"}
            </DialogTitle>
            <DialogDescription>
              Cloned into the workspace at startup under /home/workspace.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            <div className="space-y-1">
              <Label htmlFor="repo-name">Name</Label>
              <Input
                id="repo-name"
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="repo-url">URL</Label>
              <Input
                id="repo-url"
                placeholder="https://github.com/org/repo.git"
                value={form.url}
                onChange={(e) => setForm({ ...form, url: e.target.value })}
              />
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1">
                <Label htmlFor="repo-branch">Branch</Label>
                <Input
                  id="repo-branch"
                  value={form.branch}
                  onChange={(e) => setForm({ ...form, branch: e.target.value })}
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="repo-creds">Secret ref (optional)</Label>
                <Input
                  id="repo-creds"
                  placeholder="k8s Secret name with username/token"
                  value={form.credentials}
                  onChange={(e) =>
                    setForm({ ...form, credentials: e.target.value })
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
              disabled={submitting || !form.name.trim() || !form.url.trim()}
            >
              {submitting ? "Saving…" : "Save"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
