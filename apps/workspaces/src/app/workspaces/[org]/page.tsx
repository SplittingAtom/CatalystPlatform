"use client";

import { use, useCallback, useEffect, useState } from "react";
import { Boxes, ChevronRight, FolderGit2, Plus, Settings as SettingsIcon } from "lucide-react";
import { useToast } from "@catalyst/ui";
import { AppNav } from "@/components/app-nav";
import { SettingsDialog } from "@/components/settings-dialog";
import { VariablesPanel } from "@/components/variables-panel";
import { WorkspaceMetrics } from "@/components/workspace-metrics";
import {
  createProject, getAllWorkloads, getProjects,
  type Project,
} from "@/lib/api";
import { toWorkloads, type Workload } from "@/lib/workload";

const RUNNING = new Set(["ready", "starting", "provisioning", "pending"]);
function projectTag(owner: string, repo: string): string {
  return `${owner}--${repo}`.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
}

export default function WorkspacePage({ params }: { params: Promise<{ org: string }> }) {
  const { org } = use(params);
  const toast = useToast();
  const [projects, setProjects] = useState<Project[] | null>(null);
  const [instances, setWorkloads] = useState<Workload[]>([]);
  const [settingsOpen, setSettingsOpen] = useState(false);

  const load = useCallback(() => {
    getProjects(org).then(setProjects).catch((e) => toast.error((e as Error).message));
    getAllWorkloads().then((r) => setWorkloads(toWorkloads(r))).catch(() => {});
  }, [org, toast]);
  useEffect(load, [load]);

  const prefixes = (projects ?? []).map((p) => projectTag(org, p.name) + "--");
  const mine = instances.filter((i) => prefixes.some((p) => i.name.startsWith(p)));
  const running = mine.filter((i) => RUNNING.has(i.status)).length;
  const totCpu = mine.reduce((s, i) => s + (i.cpus || 0), 0);
  const totMem = mine.reduce((s, i) => s + (i.memoryMb || 0), 0);

  const onNewProject = async () => {
    const name = window.prompt(`New project in "${org}":`);
    if (!name) return;
    try { await createProject(org, name); toast.success("Project created"); load(); }
    catch (e) { toast.error((e as Error).message); }
  };

  return (
    <AppNav active="workspaces">
      {/* breadcrumb */}
      <nav className="flex items-center gap-1 text-sm text-muted-foreground">
        <a href="/" className="hover:text-foreground hover:underline">Workspaces</a>
        <ChevronRight className="h-3.5 w-3.5" />
        <span className="text-foreground font-medium">{org}</span>
      </nav>

      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold tracking-tight flex items-center gap-2">
          <Boxes className="h-6 w-6 text-primary" /> {org}
        </h1>
        <div className="flex items-center gap-2">
          <button onClick={onNewProject}
            className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90">
            <Plus className="h-4 w-4" /> New Project
          </button>
          <button onClick={() => setSettingsOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm hover:bg-secondary">
            <SettingsIcon className="h-4 w-4" /> Settings
          </button>
        </div>
      </div>

      <p className="text-sm text-muted-foreground">
        {projects?.length ?? "…"} project{projects?.length === 1 ? "" : "s"}
        {mine.length > 0 && <> · <span className="text-status-success">{running} running</span> of {mine.length} Runtime{mine.length === 1 ? "" : "s"} · {totCpu} vCPU · {Math.round(totMem / 1024)} GiB</>}
      </p>

      {/* Reserve height while projects load so the list swap doesn't shift the
          page (was a CLS ~0.125 on desktop). */}
      <div className="glow-hover rounded-lg border bg-card p-4 min-h-[8rem]">
        {projects === null ? (
          <p className="text-sm text-muted-foreground">Loading…</p>
        ) : projects.length === 0 ? (
          <p className="text-sm text-muted-foreground">No projects yet — create one to get started.</p>
        ) : (
          <ul className="divide-y">
            {projects.map((p) => {
              const inst = instances.filter((i) => i.name.startsWith(projectTag(org, p.name) + "--"));
              const run = inst.filter((i) => RUNNING.has(i.status)).length;
              return (
                <li key={p.name}>
                  <a href={`/projects/${org}/${p.name}`}
                    className="flex items-center gap-2 rounded px-2 py-2 text-sm hover:bg-secondary/50">
                    <FolderGit2 className="h-4 w-4 text-muted-foreground" />
                    <span className="font-medium">{p.name}</span>
                    {p.private && <span className="text-xs text-muted-foreground border rounded px-1.5">private</span>}
                    {run > 0 && <span className="text-xs text-status-success ml-auto">● {run} running</span>}
                  </a>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      <WorkspaceMetrics org={org} />

      <VariablesPanel level="workspace" scopeRef={org} />

      {settingsOpen && <SettingsDialog org={org} onClose={() => setSettingsOpen(false)} />}
    </AppNav>
  );
}
