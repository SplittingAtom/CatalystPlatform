// Pure model of the Workspace Picker: guards for the untrusted tool results the
// host hands back, and the ui/message content of one click. No DOM, no bridge.
import { ITEM_KIND_META, MAX_LINK_NAME, MAX_LINK_URI, type TextBlock } from "../model";

export const FOUNDRY_TOOLS = {
  picker: "open_workspace_picker",
  projects: "list_projects",
  runtimes: "list_runtimes",
} as const;

export const FOUNDRY_URI_PREFIX = "catalyst://foundry/";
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

export type FoundryTarget =
  | { kind: "workspace"; workspace: string }
  | { kind: "project"; workspace: string; project: string }
  | { kind: "application"; workspace: string; project: string; id: string; name: string };

/**
 * The ui/message that stands in for opening an application when the host
 * cannot open links itself: a sentence with the URL (hosts render it as a
 * link) plus a resource_link to the URL for hosts that render chips.
 */
export function appLinkContent(app: Application & { url: string }) {
  const name = sanitizeName(app.name);
  const text: TextBlock = { type: "text", text: `Open ${name}: ${app.url}` };
  if (name.length > MAX_LINK_NAME || app.url.length > MAX_LINK_URI) return [text];
  return [text, { type: "resource_link" as const, uri: app.url, name, title: name, _meta: { [ITEM_KIND_META]: "application" } }];
}

/** Drops backticks and control characters so a name cannot break the inserted code span. */
export function sanitizeName(name: string): string {
  // eslint-disable-next-line no-control-regex
  return name.replace(/[`\u0000-\u001f\u007f-\u009f]/g, "");
}

function segments(t: FoundryTarget): string[] {
  return t.kind === "workspace" ? [t.workspace] : t.kind === "project" ? [t.workspace, t.project] : [t.workspace, t.project, t.id];
}

export function foundryText(t: FoundryTarget): string {
  if (t.kind === "application") return "application `" + sanitizeName(t.name) + "` (runtime_id `" + t.id + "`) in `" + t.workspace + "/" + t.project + "`";
  return "`" + segments(t).join("/") + "`";
}

/** The ui/message content of one click: text, then a resource_link unless a cap would be exceeded. */
export function foundryContent(t: FoundryTarget) {
  const text: TextBlock = { type: "text", text: foundryText(t) };
  const parts = segments(t);
  const name = parts.join("/");
  const uri = FOUNDRY_URI_PREFIX + parts.map(encodeURIComponent).join("/");
  if (name.length > MAX_LINK_NAME || uri.length > MAX_LINK_URI) return [text];
  const title = t.kind === "workspace" ? t.workspace : t.kind === "project" ? t.project : sanitizeName(t.name);
  return [text, { type: "resource_link" as const, uri, name, title, _meta: { [ITEM_KIND_META]: t.kind } }];
}
