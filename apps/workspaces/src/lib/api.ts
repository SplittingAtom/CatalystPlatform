import { bff } from "./session";

export interface Capacity {
  nodes: { ready: number; total: number };
  cpu: { used: number; total: number; unit: string; percent: number };
  memory: { used: number; total: number; unit: string; percent: number };
  volumes: { count: number; provisioned_gib: number };
}

export interface Workspace {
  name: string;
}

export interface Project {
  name: string;
  full_name?: string;
  private?: boolean;
}

export const getCapacity = () => bff<Capacity>("/capacity");
export const getWorkspaces = () => bff<Workspace[]>("/workspaces");
export const getProjects = (org: string) =>
  bff<Project[]>(`/workspaces/${encodeURIComponent(org)}/projects`);

export const createWorkspace = (name: string) =>
  bff<{ org: string }>("/workspaces", {
    method: "POST",
    body: JSON.stringify({ name }),
  });

export const createProject = (org: string, name: string) =>
  bff<Project>(`/workspaces/${encodeURIComponent(org)}/projects`, {
    method: "POST",
    body: JSON.stringify({ name }),
  });
