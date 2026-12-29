"use client";

import { use, useState } from "react";
import { useRouter } from "next/navigation";
import { ArrowLeft, BrainCircuit, ChevronRight, FolderGit2, Settings as SettingsIcon, Pencil, Trash2 } from "lucide-react";
import { Card, CardContent, useConfirm, usePrompt, useToast } from "@catalyst/ui";
import { AppNav } from "@/components/app-nav";
import { RailNav, RailSection } from "@/components/left-rail";
import { WorkloadsSection } from "@/components/workloads-section";
import { FileBrowser } from "@/components/file-browser";
import { RepoView } from "@/components/repo-view";
import { SettingsDialog } from "@/components/settings-dialog";
import { StarToggle } from "@/components/star-toggle";
import { StarredSection } from "@/components/starred-section";
import { VariablesPanel } from "@/components/variables-panel";
import { deleteProject, renameProject } from "@/lib/api";
import { PROJECT_NAME_HINT, projectNameError } from "@/lib/names";

export default function ProjectPage({ params }:
  { params: Promise<{ owner: string; repo: string }> }) {
  const { owner, repo } = use(params);
  const router = useRouter();
  const toast = useToast();
  const confirm = useConfirm();
  const prompt = usePrompt();
  const [error, setError] = useState<string | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);

  const onRename = async () => {
    const name = await prompt({
      title: `Rename project "${owner}/${repo}"`,
      label: "Project name",
      hint: PROJECT_NAME_HINT,
      defaultValue: repo,
      confirmLabel: "Rename project",
      validate: projectNameError,
    });
    if (!name || name === repo) return;
    try { await renameProject(owner, repo, name); toast.success("Project renamed"); router.push(`/projects/${owner}/${name}`); }
    catch (e) { const m = (e as Error).message; setError(m); toast.error(m); }
  };
  const onDelete = async () => {
    if (!(await confirm({
      title: `Delete project "${owner}/${repo}"?`,
      description: "The repo and its Workloads will be permanently removed.",
      confirmLabel: "Delete project",
      destructive: true,
    }))) return;
    try { await deleteProject(owner, repo); toast.success("Project deleted"); router.push("/"); }
    catch (e) { const m = (e as Error).message; setError(m); toast.error(m); }
  };

  const sidebar = (
    <>
      <a href={`/workspaces/${owner}`} className="inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeft className="h-4 w-4" /> {owner}
      </a>

      <RailSection title="Project" icon={<FolderGit2 />}>
        <Card className="py-4 gap-0">
          <CardContent className="px-4 space-y-2">
            <div className="flex items-center gap-1.5">
              <span className="font-medium truncate" title={repo}>{repo}</span>
              <StarToggle type="project" id={`${owner}/${repo}`} name={repo} size="sm" />
            </div>
            <div className="text-xs text-muted-foreground truncate">{owner}/{repo}</div>
          </CardContent>
        </Card>
      </RailSection>

      <RailSection title="Build">
        <RailNav
          items={[
            {
              label: "AutoML",
              href: `/projects/${owner}/${repo}/automl`,
              icon: <BrainCircuit className="h-4 w-4" />,
            },
          ]}
        />
      </RailSection>

      <RailSection title="Actions">
        <div className="space-y-2">
          <button onClick={onRename}
            className="w-full inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm hover:bg-secondary">
            <Pencil className="h-4 w-4" /> Rename
          </button>
          <button onClick={() => setSettingsOpen(true)}
            className="w-full inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm hover:bg-secondary">
            <SettingsIcon className="h-4 w-4" /> Settings
          </button>
          <button onClick={onDelete}
            className="w-full inline-flex items-center gap-1.5 rounded-md border border-status-error/40 text-status-error px-3 py-1.5 text-sm hover:bg-status-error/10">
            <Trash2 className="h-4 w-4" /> Delete
          </button>
        </div>
      </RailSection>
    </>
  );

  return (
    <AppNav sidebar={sidebar}>
      {/* clickable breadcrumb: root → workspace page → current repo */}
      <nav className="flex items-center gap-1 text-sm text-muted-foreground">
        <a href="/" className="hover:text-foreground hover:underline">Workspaces</a>
        <ChevronRight className="h-3.5 w-3.5" />
        <a href={`/workspaces/${owner}`} className="hover:text-foreground hover:underline">{owner}</a>
        <ChevronRight className="h-3.5 w-3.5" />
        <span className="text-foreground font-medium">{repo}</span>
      </nav>
      <div className="flex items-center gap-1.5">
        <h1 className="text-2xl font-semibold tracking-tight">{repo}</h1>
        <StarToggle type="project" id={`${owner}/${repo}`} name={repo} />
      </div>

      {error && (
        <div className="rounded-md border border-status-error/40 bg-status-error/5 px-4 py-2 text-sm text-status-error">
          {error}
        </div>
      )}
      {settingsOpen && (
        <SettingsDialog org={owner} repo={repo} onClose={() => setSettingsOpen(false)} />
      )}

      {/* Starred first, then this project's Runtimes, repo, and config
          (spec e9523fa8 D1). */}
      <StarredSection />
      <WorkloadsSection owner={owner} repo={repo} onError={setError} />
      <FileBrowser owner={owner} repo={repo} onError={setError} />
      <RepoView owner={owner} repo={repo} onError={setError} />
      <VariablesPanel level="project" scopeRef={`${owner}/${repo}`} collapsible />
    </AppNav>
  );
}
