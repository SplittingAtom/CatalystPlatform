"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Boxes, Circle, Cpu, FolderGit2, HardDrive, MemoryStick, Moon, Plus,
  Settings as SettingsIcon,
} from "lucide-react";
import {
  Card, CardAction, CardContent, CardDescription, CardFooter, CardHeader, CardTitle, usePrompt,
} from "@catalyst/ui";
import { NEW_WORKSPACE_PROMPT, newProjectPrompt } from "@/lib/names";
import { SettingsDialog } from "@/components/settings-dialog";
import {
  createProject, createWorkspace, getAllWorkloads, getProjects, getWorkspaces,
  type Project, type Workspace,
} from "@/lib/api";
import { toWorkloads, type Workload } from "@/lib/workload";
import { SessionError } from "@/lib/session";

const RUNNING_STATES = new Set(["ready", "starting", "provisioning", "pending"]);
function projectTag(owner: string, repo: string): string {
  return `${owner}--${repo}`.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
}

/**
 * Workspaces as a responsive tile grid (landing-page main column). Each tile
 * carries the workspace's project count, running/hibernated Runtime counts,
 * aggregate resources, and inline actions (Open, New Project, Settings).
 */
export function WorkspaceTiles({ onAuthError }: { onAuthError: () => void }) {
  const prompt = usePrompt();
  const [workspaces, setWorkspaces] = useState<Workspace[] | null>(null);
  const [instances, setWorkloads] = useState<Workload[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [query, setQuery] = useState("");

  const load = useCallback(() => {
    getWorkspaces()
      .then(setWorkspaces)
      .catch((e) => {
        if (e instanceof SessionError) onAuthError();
        else setError(e.message);
      });
    getAllWorkloads().then((r) => setWorkloads(toWorkloads(r))).catch(() => {});
  }, [onAuthError]);
  useEffect(load, [load]);

  const onCreate = async () => {
    const name = await prompt(NEW_WORKSPACE_PROMPT);
    if (!name) return;
    setCreating(true);
    setError(null);
    try {
      await createWorkspace(name);
      load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setCreating(false);
    }
  };

  const q = query.trim().toLowerCase();
  const shown = workspaces && (q ? workspaces.filter((ws) => ws.name.toLowerCase().includes(q)) : workspaces);

  return (
    <section>
      <div className="flex items-center justify-between gap-3 mb-4">
        <h2 className="text-lg font-semibold flex items-center gap-2">
          <Boxes className="h-5 w-5 text-primary" /> Workspaces
          {workspaces && <span className="text-sm font-normal text-muted-foreground">{workspaces.length}</span>}
        </h2>
        <button
          onClick={onCreate}
          disabled={creating}
          className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90 disabled:opacity-50"
        >
          <Plus className="h-4 w-4" /> New Workspace
        </button>
      </div>

      {error && <p className="text-sm text-status-error mb-3">{error}</p>}

      {workspaces && workspaces.length > 0 && (
        <input
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search workspaces…"
          className="mb-4 w-full max-w-xs rounded-md border bg-background px-3 py-1.5 text-sm"
        />
      )}

      {workspaces === null ? (
        <p className="text-sm text-muted-foreground">Loading workspaces…</p>
      ) : workspaces.length === 0 ? (
        <OnboardingGuide onCreate={onCreate} />
      ) : shown && shown.length === 0 ? (
        <p className="text-sm text-muted-foreground">No workspaces match “{query}”.</p>
      ) : (
        <div className="grid gap-4 grid-cols-[repeat(auto-fill,minmax(300px,1fr))]">
          {shown!.map((ws) => (
            <WorkspaceTile key={ws.name} name={ws.name} instances={instances} onError={setError} onChanged={load} />
          ))}
        </div>
      )}
    </section>
  );
}

function WorkspaceTile({ name, instances, onError, onChanged }: {
  name: string; instances: Workload[]; onError: (m: string) => void; onChanged: () => void;
}) {
  const prompt = usePrompt();
  const [projects, setProjects] = useState<Project[] | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);

  const loadProjects = useCallback(() => {
    getProjects(name).then(setProjects).catch((e) => onError((e as Error).message));
  }, [name, onError]);
  useEffect(() => { loadProjects(); }, [loadProjects]);

  const prefixes = (projects ?? []).map((p) => projectTag(name, p.name) + "--");
  const mine = instances.filter((i) => prefixes.some((p) => i.name.startsWith(p)));
  const running = mine.filter((i) => RUNNING_STATES.has(i.status)).length;
  const hibernated = mine.filter((i) => i.status === "stopped").length;
  const totCpu = mine.reduce((s, i) => s + (i.cpus || 0), 0);
  const totMem = mine.reduce((s, i) => s + (i.memoryMb || 0), 0);
  const totGb = mine.reduce((s, i) => s + (i.storageGb || 0), 0);

  const onNewProject = async () => {
    const proj = await prompt(newProjectPrompt(name));
    if (!proj) return;
    try { await createProject(name, proj); loadProjects(); onChanged(); }
    catch (e) { onError((e as Error).message); }
  };

  return (
    <Card className="relative">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 min-w-0">
          <FolderGit2 className="h-5 w-5 text-primary shrink-0" />
          <a href={`/workspaces/${name}`} className="truncate hover:text-primary hover:underline" title={name}>
            {name}
          </a>
        </CardTitle>
        <CardAction>
          <button onClick={() => setSettingsOpen(true)} title="Workspace settings"
            className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-secondary">
            <SettingsIcon className="h-4 w-4" />
          </button>
        </CardAction>
        <CardDescription className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
          <span className="inline-flex items-center gap-1">
            <FolderGit2 className="h-3.5 w-3.5" />
            {projects === null ? "…" : `${projects.length} project${projects.length === 1 ? "" : "s"}`}
          </span>
          {running > 0 && (
            <span className="inline-flex items-center gap-1 text-status-success">
              <Circle className="h-2 w-2 fill-current" /> {running} running
            </span>
          )}
          {hibernated > 0 && (
            <span className="inline-flex items-center gap-1">
              <Moon className="h-3.5 w-3.5" /> {hibernated} hibernated
            </span>
          )}
        </CardDescription>
      </CardHeader>

      {(mine.length > 0 || (projects?.length ?? 0) > 0) && (
      <CardContent className="space-y-3">
        {mine.length > 0 && (
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
            <span className="inline-flex items-center gap-1"><Cpu className="h-3.5 w-3.5" /> {totCpu} vCPU</span>
            <span className="inline-flex items-center gap-1"><MemoryStick className="h-3.5 w-3.5" /> {Math.round(totMem / 1024)} GiB</span>
            <span className="inline-flex items-center gap-1"><HardDrive className="h-3.5 w-3.5" /> {totGb} GiB</span>
          </div>
        )}

        {/* Project peek: first few, link to the rest. */}
        {projects && projects.length > 0 && (
          <div className="-mx-1.5 space-y-0.5">
            {projects.slice(0, 3).map((p) => (
              <a key={p.name} href={`/projects/${name}/${p.name}`}
                className="flex items-center gap-1.5 rounded px-1.5 py-1 text-sm hover:bg-secondary/60">
                <FolderGit2 className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
                <span className="truncate">{p.name}</span>
                {p.private && <span className="text-[10px] text-muted-foreground border rounded px-1">private</span>}
              </a>
            ))}
            {projects.length > 3 && (
              <a href={`/workspaces/${name}`} className="block px-1.5 py-1 text-xs text-primary hover:underline">
                +{projects.length - 3} more
              </a>
            )}
          </div>
        )}
      </CardContent>
      )}

      <CardFooter className="mt-auto border-t gap-2">
        <a href={`/workspaces/${name}`}
          className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90">
          Open
        </a>
        <button onClick={onNewProject}
          className="ml-auto inline-flex items-center gap-1 text-xs text-primary hover:underline">
          <Plus className="h-3.5 w-3.5" /> New Project
        </button>
      </CardFooter>

      {settingsOpen && <SettingsDialog org={name} onClose={() => setSettingsOpen(false)} />}
    </Card>
  );
}

function OnboardingGuide({ onCreate }: { onCreate: () => void }) {
  const steps = [
    ["Create a Workspace", "A Workspace is your team space (a Forgejo org). Start with one below."],
    ["Add a Project", "A Project is a git repo inside the workspace — your code, notebooks, and files."],
    ["Provision a Workload", "Pick a Container (JupyterLab, code-server, marimo, n8n, Langflow, Claude Code), size CPU/RAM/disk, and Provision. Your repo clones in."],
    ["Connect & work", "Open the Workload UI, edit and run, commit — your commits appear back on the Project page."],
  ];
  return (
    <Card className="max-w-2xl">
      <CardHeader>
        <CardTitle as="h3" className="flex items-center gap-2 text-lg">
          <Boxes className="h-5 w-5 text-primary" /> Welcome to Catalyst Foundry
        </CardTitle>
        <CardDescription>
          Notebooks, agents, and apps on the Catalyst platform. Four steps to your first Workload:
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-5">
        <ol className="space-y-3">
          {steps.map(([title, body], idx) => (
            <li key={title} className="flex gap-3">
              <span className="flex-shrink-0 h-6 w-6 rounded-full bg-primary/15 text-primary text-xs font-semibold grid place-items-center">{idx + 1}</span>
              <div>
                <p className="text-sm font-medium">{title}</p>
                <p className="text-sm text-muted-foreground">{body}</p>
              </div>
            </li>
          ))}
        </ol>
        <button onClick={onCreate}
          className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90">
          <Plus className="h-4 w-4" /> Create your first Workspace
        </button>
      </CardContent>
    </Card>
  );
}
