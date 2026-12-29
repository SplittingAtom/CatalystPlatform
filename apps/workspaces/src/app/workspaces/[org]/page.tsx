"use client";

import { use, useCallback, useEffect, useState } from "react";
import {
  ArrowLeft, Boxes, Circle, Cpu, FolderGit2, MemoryStick, Plus,
  Settings as SettingsIcon,
} from "lucide-react";
import {
  Card, CardContent, CardHeader, CardTitle, usePrompt, useToast,
} from "@catalyst/ui";
import { AppNav } from "@/components/app-nav";
import { RailSection, RailStat } from "@/components/left-rail";
import { SettingsDialog } from "@/components/settings-dialog";
import { StarredSection } from "@/components/starred-section";
import { VariablesPanel } from "@/components/variables-panel";
import { WorkspaceMetrics } from "@/components/workspace-metrics";
import {
  createProject, getAllWorkloads, getProjects,
  type Project,
} from "@/lib/api";
import { newProjectPrompt } from "@/lib/names";
import { toWorkloads, type Workload } from "@/lib/workload";

const RUNNING = new Set(["ready", "starting", "provisioning", "pending"]);
function projectTag(owner: string, repo: string): string {
  return `${owner}--${repo}`.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
}

export default function WorkspacePage({ params }: { params: Promise<{ org: string }> }) {
  const { org } = use(params);
  const toast = useToast();
  const prompt = usePrompt();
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
    const name = await prompt(newProjectPrompt(org));
    if (!name) return;
    try { await createProject(org, name); toast.success("Project created"); load(); }
    catch (e) { toast.error((e as Error).message); }
  };

  const sidebar = (
    <>
      <a href="/" className="inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeft className="h-4 w-4" /> Workspaces
      </a>

      <RailSection title="Workspace" icon={<Boxes />}>
        <Card className="py-2 gap-0">
          <CardContent className="px-2 space-y-0.5">
            <div className="px-2 py-1 font-medium truncate" title={org}>{org}</div>
            <RailStat label="Projects" value={projects?.length ?? "…"} icon={<FolderGit2 />} />
            <RailStat label="Running" icon={<Circle className="fill-current text-status-success" />}
              value={<span className="text-status-success">{running}</span>} />
            <RailStat label="vCPU" value={totCpu} icon={<Cpu />} />
            <RailStat label="Memory" value={`${Math.round(totMem / 1024)} GiB`} icon={<MemoryStick />} />
          </CardContent>
        </Card>
      </RailSection>

      <RailSection title="Actions">
        <div className="space-y-2">
          <button onClick={onNewProject}
            className="w-full inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90">
            <Plus className="h-4 w-4" /> New Project
          </button>
          <button onClick={() => setSettingsOpen(true)}
            className="w-full inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm hover:bg-secondary">
            <SettingsIcon className="h-4 w-4" /> Settings
          </button>
        </div>
      </RailSection>

      <RailSection title="Metrics">
        <WorkspaceMetrics org={org} />
      </RailSection>
    </>
  );

  return (
    <AppNav active="workspaces" sidebar={sidebar}>
      <div className="flex items-center gap-2">
        <h1 className="text-2xl font-semibold tracking-tight flex items-center gap-2">
          <Boxes className="h-6 w-6 text-primary" /> {org}
        </h1>
        <span className="text-sm text-muted-foreground">
          {projects?.length ?? "…"} project{projects?.length === 1 ? "" : "s"}
        </span>
      </div>

      <StarredSection />

      <section>
        <h2 className="text-lg font-semibold mb-3 flex items-center gap-2">
          <FolderGit2 className="h-5 w-5 text-primary" /> Projects
        </h2>
        {projects === null ? (
          <p className="text-sm text-muted-foreground">Loading…</p>
        ) : projects.length === 0 ? (
          <Card>
            <CardContent className="text-sm text-muted-foreground">
              No projects yet — create one to get started.
            </CardContent>
          </Card>
        ) : (
          <div className="grid gap-4 grid-cols-[repeat(auto-fill,minmax(280px,1fr))]">
            {projects.map((p) => (
              <ProjectTile key={p.name} org={org} project={p} instances={instances} />
            ))}
          </div>
        )}
      </section>

      <VariablesPanel level="workspace" scopeRef={org} />

      {settingsOpen && <SettingsDialog org={org} onClose={() => setSettingsOpen(false)} />}
    </AppNav>
  );
}

function ProjectTile({ org, project: p, instances }: {
  org: string; project: Project; instances: Workload[];
}) {
  const inst = instances.filter((i) => i.name.startsWith(projectTag(org, p.name) + "--"));
  const run = inst.filter((i) => RUNNING.has(i.status)).length;
  const stopped = inst.filter((i) => i.status === "stopped").length;

  return (
    <a href={`/projects/${org}/${p.name}`} className="block">
      <Card className="h-full py-4 gap-3">
        <CardHeader className="px-4">
          <CardTitle className="flex items-center gap-2 min-w-0">
            <FolderGit2 className="h-5 w-5 text-primary shrink-0" />
            <span className="truncate" title={p.name}>{p.name}</span>
            {p.private && <span className="ml-auto text-[10px] font-normal text-muted-foreground border rounded px-1.5 shrink-0">private</span>}
          </CardTitle>
        </CardHeader>
        <CardContent className="px-4">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
            <span>{inst.length} Runtime{inst.length === 1 ? "" : "s"}</span>
            {run > 0 && (
              <span className="inline-flex items-center gap-1 text-status-success">
                <Circle className="h-2 w-2 fill-current" /> {run} running
              </span>
            )}
            {stopped > 0 && <span>◐ {stopped} hibernated</span>}
          </div>
        </CardContent>
      </Card>
    </a>
  );
}
