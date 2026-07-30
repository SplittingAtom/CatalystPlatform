"use client";

import { useCallback, useEffect, useState } from "react";
import { ChevronRight, FolderGit2, Plus, Boxes, Settings as SettingsIcon } from "lucide-react";
import { SettingsDialog } from "@/components/settings-dialog";
import {
  createProject,
  createWorkspace,
  getAllWorkloads,
  getProjects,
  getWorkspaces,
  type Project,
  type Workspace,
} from "@/lib/api";
import { toWorkloads, type Workload } from "@/lib/workload";

import { SessionError } from "@/lib/session";

const RUNNING_STATES = new Set(["ready", "starting", "provisioning", "pending"]);
// Mirror the BFF _project_tag: re.sub("[^a-z0-9]+","-", f"{owner}--{repo}").
function projectTag(owner: string, repo: string): string {
  return `${owner}--${repo}`.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
}

export function WorkspacesList({ onAuthError }: { onAuthError: () => void }) {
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
    const name = window.prompt("New workspace name (lowercase, letters/numbers/-):");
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

  return (
    <section>
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-lg font-semibold flex items-center gap-2">
          <Boxes className="h-5 w-5 text-primary" /> Workspaces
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
          className="mb-3 w-full max-w-xs rounded-md border bg-background px-3 py-1.5 text-sm"
        />
      )}

      {workspaces === null ? (
        <p className="text-sm text-muted-foreground">Loading workspaces…</p>
      ) : workspaces.length === 0 ? (
        <OnboardingGuide onCreate={onCreate} />
      ) : (
        (() => {
          const q = query.trim().toLowerCase();
          const shown = q ? workspaces.filter((ws) => ws.name.toLowerCase().includes(q)) : workspaces;
          return shown.length === 0 ? (
            <p className="text-sm text-muted-foreground">No workspaces match “{query}”.</p>
          ) : (
            <ul className="space-y-2">
              {shown.map((ws) => (
                <WorkspaceRow key={ws.name} name={ws.name} instances={instances} filter={q} onError={setError} />
              ))}
            </ul>
          );
        })()
      )}
    </section>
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
    <div className="glow-hover rounded-lg border bg-card p-6">
      <div className="flex items-center gap-2 mb-1">
        <Boxes className="h-5 w-5 text-primary" />
        <h3 className="text-lg font-semibold">Welcome to Catalyst Foundry</h3>
      </div>
      <p className="text-sm text-muted-foreground mb-4">
        Notebooks, agents, and apps on the Catalyst platform. Four steps to your first Workload:
      </p>
      <ol className="space-y-3 mb-5">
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
    </div>
  );
}

function WorkspaceRow({ name, instances, filter = "", onError }:
  { name: string; instances: Workload[]; filter?: string; onError: (m: string) => void }) {
  const [open, setOpen] = useState(false);
  const [projects, setProjects] = useState<Project[] | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);

  // Summary: attribute instances to this workspace via its project tags
  // (each workload is named <projectTag>--<label>).
  const projectPrefixes = (projects ?? []).map((p) => projectTag(name, p.name) + "--");
  const mine = instances.filter((i) => projectPrefixes.some((p) => i.name.startsWith(p)));
  const running = mine.filter((i) => RUNNING_STATES.has(i.status)).length;
  const hibernated = mine.filter((i) => i.status === "stopped").length;
  const totCpu = mine.reduce((s, i) => s + (i.cpus || 0), 0);
  const totMem = mine.reduce((s, i) => s + (i.memoryMb || 0), 0);
  const totGb = mine.reduce((s, i) => s + (i.storageGb || 0), 0);

  const loadProjects = useCallback(() => {
    getProjects(name).then(setProjects).catch((e) => onError((e as Error).message));
  }, [name, onError]);

  // Load the project count for the summary as soon as the row mounts.
  useEffect(() => { loadProjects(); }, [loadProjects]);

  // When a search is active, expand to reveal matching projects.
  const expanded = open || filter.length > 0;

  const toggle = () => {
    const next = !open;
    setOpen(next);
    if (next && projects === null) loadProjects();
  };

  const onNewProject = async () => {
    const proj = window.prompt(`New project in "${name}":`);
    if (!proj) return;
    try {
      await createProject(name, proj);
      loadProjects();
    } catch (e) {
      onError((e as Error).message);
    }
  };

  return (
    <li className="glow-hover rounded-lg border bg-card">
      <div className="flex items-center">
        <button
          onClick={toggle}
          className="flex-1 flex items-center gap-2 px-4 py-3 text-left hover:bg-secondary/50 rounded-l-lg"
        >
          <ChevronRight className={`h-4 w-4 transition-transform ${expanded ? "rotate-90" : ""}`} />
          <a href={`/workspaces/${name}`} onClick={(e) => e.stopPropagation()}
            className="font-medium hover:text-primary hover:underline">{name}</a>
          <span className="ml-3 flex items-center gap-3 text-xs text-muted-foreground">
            {projects !== null && <span>{projects.length} project{projects.length === 1 ? "" : "s"}</span>}
            {running > 0 && <span className="text-status-success">● {running} running</span>}
            {hibernated > 0 && <span>◐ {hibernated} hibernated</span>}
            {mine.length > 0 && <span>{totCpu} vCPU · {Math.round(totMem / 1024)} GiB · {totGb} GiB disk</span>}
          </span>
        </button>
        <button onClick={() => setSettingsOpen(true)} title="Workspace settings"
          className="px-3 py-3 text-muted-foreground hover:text-foreground">
          <SettingsIcon className="h-4 w-4" />
        </button>
      </div>
      {settingsOpen && <SettingsDialog org={name} onClose={() => setSettingsOpen(false)} />}
      {expanded && (
        <div className="border-t px-4 py-2">
          <div className="flex items-center justify-between py-1">
            <span className="text-xs uppercase tracking-wide text-muted-foreground">Projects</span>
            <button
              onClick={onNewProject}
              className="inline-flex items-center gap-1 text-xs text-primary hover:underline"
            >
              <Plus className="h-3 w-3" /> New Project
            </button>
          </div>
          {projects === null ? (
            <p className="text-sm text-muted-foreground py-2">Loading…</p>
          ) : projects.length === 0 ? (
            <p className="text-sm text-muted-foreground py-2">No projects yet.</p>
          ) : (
            <ul className="divide-y">
              {projects.filter((p) => !filter || p.name.toLowerCase().includes(filter)).map((p) => (
                <li key={p.name} className="py-1 text-sm">
                  <a href={`/projects/${name}/${p.name}`}
                    className="flex items-center gap-2 rounded px-2 py-1 hover:bg-secondary/50">
                    <FolderGit2 className="h-4 w-4 text-muted-foreground" />
                    <span>{p.name}</span>
                    {p.private && (
                      <span className="text-xs text-muted-foreground border rounded px-1.5">private</span>
                    )}
                  </a>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </li>
  );
}
