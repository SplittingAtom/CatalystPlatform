"use client";

import { use, useState } from "react";
import { AppShell, TopNav, ThemeToggle } from "@catalyst/ui";
import { useRouter } from "next/navigation";
import { Settings as SettingsIcon, Pencil, Trash2 } from "lucide-react";
import { useToast } from "@catalyst/ui";
import { ProvisioningPanel } from "@/components/provisioning-panel";
import { FileBrowser } from "@/components/file-browser";
import { RepoView } from "@/components/repo-view";
import { SettingsDialog } from "@/components/settings-dialog";
import { deleteProject, renameProject } from "@/lib/api";

export default function ProjectPage({ params }:
  { params: Promise<{ owner: string; repo: string }> }) {
  const { owner, repo } = use(params);
  const router = useRouter();
  const toast = useToast();
  const [error, setError] = useState<string | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);

  const onRename = async () => {
    const name = window.prompt("Rename project to:", repo);
    if (!name || name === repo) return;
    try { await renameProject(owner, repo, name); toast.success("Project renamed"); router.push(`/projects/${owner}/${name}`); }
    catch (e) { const m = (e as Error).message; setError(m); toast.error(m); }
  };
  const onDelete = async () => {
    if (!window.confirm(`Delete project "${owner}/${repo}"?\n\nThe repo and its running containers will be permanently removed.`)) return;
    try { await deleteProject(owner, repo); toast.success("Project deleted"); router.push("/"); }
    catch (e) { const m = (e as Error).message; setError(m); toast.error(m); }
  };

  const header = (
    <TopNav
      brand={
        <a href="/" className="flex items-center gap-2 font-semibold">
          <span className="text-primary">Catalyst</span>
          <span className="text-muted-foreground">Workspaces</span>
        </a>
      }
      items={[
        { label: "Workspaces", href: "/" },
        { label: `${owner}/${repo}`, href: `/projects/${owner}/${repo}`, active: true },
      ]}
      right={<ThemeToggle />}
    />
  );

  return (
    <AppShell header={header} mainClassName="px-4 py-6 flex-1 overflow-auto">
      <div className="max-w-5xl mx-auto space-y-6">
        <div className="flex items-center justify-between">
          <h1 className="text-2xl font-semibold tracking-tight">{owner} / {repo}</h1>
          <div className="flex items-center gap-2">
            <button onClick={onRename}
              className="inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm hover:bg-secondary">
              <Pencil className="h-4 w-4" /> Rename
            </button>
            <button onClick={() => setSettingsOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm hover:bg-secondary">
              <SettingsIcon className="h-4 w-4" /> Settings
            </button>
            <button onClick={onDelete}
              className="inline-flex items-center gap-1.5 rounded-md border border-status-error/40 text-status-error px-3 py-1.5 text-sm hover:bg-status-error/10">
              <Trash2 className="h-4 w-4" /> Delete
            </button>
          </div>
        </div>
        {settingsOpen && (
          <SettingsDialog org={owner} repo={repo} onClose={() => setSettingsOpen(false)} />
        )}
        {error && (
          <div className="rounded-md border border-status-error/40 bg-status-error/5 px-4 py-2 text-sm text-status-error">
            {error}
          </div>
        )}
        {/* TOP: provisioning panel */}
        <ProvisioningPanel owner={owner} repo={repo} onError={setError} />
        {/* BOTTOM: the Project's git repo — full file browser + README/commits */}
        <FileBrowser owner={owner} repo={repo} onError={setError} />
        <RepoView owner={owner} repo={repo} onError={setError} />
      </div>
    </AppShell>
  );
}
