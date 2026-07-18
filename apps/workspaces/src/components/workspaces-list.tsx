"use client";

import { useCallback, useEffect, useState } from "react";
import { ChevronRight, FolderGit2, Plus, Boxes, Settings as SettingsIcon } from "lucide-react";
import { EmptyState } from "@catalyst/ui";
import { SettingsDialog } from "@/components/settings-dialog";
import {
  createProject,
  createWorkspace,
  getProjects,
  getWorkspaces,
  type Project,
  type Workspace,
} from "@/lib/api";
import { SessionError } from "@/lib/session";

export function WorkspacesList({ onAuthError }: { onAuthError: () => void }) {
  const [workspaces, setWorkspaces] = useState<Workspace[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  const load = useCallback(() => {
    getWorkspaces()
      .then(setWorkspaces)
      .catch((e) => {
        if (e instanceof SessionError) onAuthError();
        else setError(e.message);
      });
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

      {workspaces === null ? (
        <p className="text-sm text-muted-foreground">Loading workspaces…</p>
      ) : workspaces.length === 0 ? (
        <EmptyState
          icon={<Boxes />}
          title="No workspaces yet"
          description="Create your first workspace to start a project."
        />
      ) : (
        <ul className="space-y-2">
          {workspaces.map((ws) => (
            <WorkspaceRow key={ws.name} name={ws.name} onError={setError} />
          ))}
        </ul>
      )}
    </section>
  );
}

function WorkspaceRow({ name, onError }: { name: string; onError: (m: string) => void }) {
  const [open, setOpen] = useState(false);
  const [projects, setProjects] = useState<Project[] | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);

  const loadProjects = useCallback(() => {
    getProjects(name).then(setProjects).catch((e) => onError((e as Error).message));
  }, [name, onError]);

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
          <ChevronRight className={`h-4 w-4 transition-transform ${open ? "rotate-90" : ""}`} />
          <span className="font-medium">{name}</span>
        </button>
        <button onClick={() => setSettingsOpen(true)} title="Workspace settings"
          className="px-3 py-3 text-muted-foreground hover:text-foreground">
          <SettingsIcon className="h-4 w-4" />
        </button>
      </div>
      {settingsOpen && <SettingsDialog org={name} onClose={() => setSettingsOpen(false)} />}
      {open && (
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
              {projects.map((p) => (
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
