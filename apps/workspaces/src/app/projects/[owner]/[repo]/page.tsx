"use client";

import { use, useState } from "react";
import { AppShell, TopNav, ThemeToggle } from "@catalyst/ui";
import { ProvisioningPanel } from "@/components/provisioning-panel";
import { FileBrowser } from "@/components/file-browser";
import { RepoView } from "@/components/repo-view";

export default function ProjectPage({ params }:
  { params: Promise<{ owner: string; repo: string }> }) {
  const { owner, repo } = use(params);
  const [error, setError] = useState<string | null>(null);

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
