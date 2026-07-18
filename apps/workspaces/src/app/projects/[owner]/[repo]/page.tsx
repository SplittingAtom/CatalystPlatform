"use client";

import { use, useState } from "react";
import { AppShell, TopNav, ThemeToggle } from "@catalyst/ui";
import { Settings as SettingsIcon } from "lucide-react";
import { ProvisioningPanel } from "@/components/provisioning-panel";
import { FileBrowser } from "@/components/file-browser";
import { RepoView } from "@/components/repo-view";
import { SettingsDialog } from "@/components/settings-dialog";

export default function ProjectPage({ params }:
  { params: Promise<{ owner: string; repo: string }> }) {
  const { owner, repo } = use(params);
  const [error, setError] = useState<string | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);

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
          <button onClick={() => setSettingsOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm hover:bg-secondary">
            <SettingsIcon className="h-4 w-4" /> Settings
          </button>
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
