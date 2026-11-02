// Lazy tree state: workspaces -> projects -> applications. Each node's children
// are fetched by exactly one tools/call, the first time it is expanded.
import type { Application, Project, Workspace } from "./model";

export type Load<T> = { state: "idle" } | { state: "loading" } | { state: "ready"; items: T[] } | { state: "error"; error: string };

export interface ProjectNode {
  project: Project;
  open: boolean;
  apps: Load<Application>;
}

export interface WorkspaceNode {
  workspace: Workspace;
  open: boolean;
  projects: Load<ProjectNode>;
}

export function workspaceNodes(workspaces: Workspace[]): WorkspaceNode[] {
  return workspaces.map((workspace) => ({ workspace, open: false, projects: { state: "idle" } }));
}

export function updateWorkspace(nodes: WorkspaceNode[], ref: string, f: (n: WorkspaceNode) => WorkspaceNode): WorkspaceNode[] {
  return nodes.map((n) => (n.workspace.ref === ref ? f(n) : n));
}

export function updateProject(nodes: WorkspaceNode[], workspace: string, project: string, f: (n: ProjectNode) => ProjectNode): WorkspaceNode[] {
  return updateWorkspace(nodes, workspace, (w) =>
    w.projects.state !== "ready" ? w : { ...w, projects: { state: "ready", items: w.projects.items.map((p) => (p.project.ref === project ? f(p) : p)) } },
  );
}
