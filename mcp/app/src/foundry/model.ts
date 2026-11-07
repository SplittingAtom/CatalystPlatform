// Pure model of the Workspace Picker: guards for the untrusted tool results the
// host hands back. No DOM, no bridge. (Clicks no longer insert anything into the
// chat — owner decision 2026-11-07: a workspace or project expands, an
// application opens.)
import { MAX_LINK_URI } from "../model";

export const FOUNDRY_TOOLS = {
  picker: "open_workspace_picker",
  projects: "list_projects",
  runtimes: "list_runtimes",
} as const;

const MAX_NAME = 200;

const WORKSPACE_REF = /^[a-z0-9][a-z0-9._-]{0,99}$/;
const PROJECT_REF = /^[A-Za-z0-9._-]{1,100}$/;
const RUNTIME_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const STATUS = /^[a-z_]{1,32}$/;

export interface Workspace {
  ref: string;
  name: string;
}
export interface Project {
  ref: string;
  private: boolean;
}
export interface Application {
  id: string;
  name: string;
  status: string;
  /** https://<subdomain>.<apps domain>, from the server; absent until provisioned. */
  url?: string;
}

// An application URL as foundry-mcp builds it: https and a bare host, nothing else.
const APP_URL = /^https:\/\/[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$/;

export function validAppURL(v: unknown): v is string {
  return typeof v === "string" && v.length <= MAX_LINK_URI && APP_URL.test(v);
}

function isObject(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null;
}

function listOf(v: unknown, key: string): Record<string, unknown>[] {
  const list = isObject(v) ? v[key] : undefined;
  return Array.isArray(list) ? list.filter(isObject) : [];
}

export function validWorkspaceRef(v: unknown): v is string {
  return typeof v === "string" && WORKSPACE_REF.test(v);
}

export function validProjectRef(v: unknown): v is string {
  return typeof v === "string" && v !== "." && v !== ".." && PROJECT_REF.test(v);
}

export function workspacesOf(structured: unknown): Workspace[] {
  return listOf(structured, "workspaces")
    .filter((w) => validWorkspaceRef(w.ref))
    .map((w) => ({ ref: w.ref as string, name: typeof w.name === "string" && w.name.length <= MAX_NAME && w.name !== "" ? w.name : (w.ref as string) }));
}

export function projectsOf(v: unknown): Project[] {
  return listOf(v, "projects")
    .filter((p) => validProjectRef(p.ref))
    .map((p) => ({ ref: p.ref as string, private: p.private === true }));
}

/** Application runtimes only: Agent runtimes are never shown (owner rule). */
export function applicationsOf(v: unknown): Application[] {
  return listOf(v, "runtimes")
    .filter(
      (r) =>
        typeof r.id === "string" && RUNTIME_ID.test(r.id) &&
        typeof r.name === "string" && r.name.length <= MAX_NAME &&
        typeof r.status === "string" && STATUS.test(r.status) &&
        (r.type === undefined || r.type === "application"),
    )
    .map((r) => ({
      id: r.id as string, name: r.name as string, status: r.status as string,
      ...(validAppURL(r.url) ? { url: r.url } : {}),
    }));
}
