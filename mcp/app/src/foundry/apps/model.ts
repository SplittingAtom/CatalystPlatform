// Pure model of the Foundry Application Picker (CAT-250): guards for the
// untrusted structuredContent of open_application_picker and get_app_icons,
// the monogram fallback and the status note. No DOM, no bridge.

export const PICKER_TOOL = "open_application_picker";
export const ICONS_TOOL = "get_app_icons";
export const START_TOOL = "start_runtime";
export const STOP_TOOL = "stop_runtime";

const MAX_NAME = 200;
const MAX_TEXT = 300;
const MAX_ICON_CHARS = 140_000; // 96 KiB of image, base64-encoded, plus its header
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const TOKEN = /^[a-z_]{1,32}$/;
const WORKSPACE_REF = /^[a-z0-9][a-z0-9._-]{0,99}$/;
// Only https://<host> is opened: no userinfo, path, query or fragment (the
// server builds exactly that; anything else is not an app URL).
const APP_URL = /^https:\/\/[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$/;
const DATA_ICON = /^data:image\/(png|x-icon|vnd\.microsoft\.icon|svg\+xml|gif|jpeg|webp);base64,[A-Za-z0-9+/]+={0,2}$/;

export interface PickerApp {
  id: string;
  name: string;
  /** A status token; "unknown" when the server sent none usable. */
  status: string;
  statusMessage?: string;
  project?: string;
  /** The workspace the app's Runtime belongs to; start/stop need it. */
  workspaceRef?: string;
  /** Present only when it is a well-formed https://<host> URL. */
  url?: string;
}

export interface Opened {
  apps: PickerApp[];
  /** Workspaces that could not be listed (the rest still are). */
  failed: number;
  truncated: boolean;
  /** Why there is nothing to show, when the server says. */
  reason?: string;
}

const isObject = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);

function str(v: unknown, max: number): string | undefined {
  if (typeof v !== "string") return undefined;
  const s = v.replace(/[\u0000-\u001f\u007f]/g, " ").trim();
  return s ? s.slice(0, max) : undefined;
}

function app(v: unknown): PickerApp | null {
  if (!isObject(v) || typeof v.runtime_id !== "string" || !UUID.test(v.runtime_id)) return null;
  const url = typeof v.url === "string" && APP_URL.test(v.url) ? v.url : undefined;
  return {
    id: v.runtime_id,
    name: str(v.name, MAX_NAME) ?? "app",
    status: typeof v.status === "string" && TOKEN.test(v.status) ? v.status : "unknown",
    statusMessage: str(v.status_message, MAX_TEXT),
    project: str(v.project_ref, MAX_NAME),
    workspaceRef: typeof v.workspace_ref === "string" && WORKSPACE_REF.test(v.workspace_ref) ? v.workspace_ref : undefined,
    url,
  };
}

/** open_application_picker's result, or null when it is not one. */
export function openedOf(value: unknown): Opened | null {
  if (!isObject(value) || !Array.isArray(value.apps)) return null;
  const seen = new Set<string>();
  const apps: PickerApp[] = [];
  for (const raw of value.apps) {
    const a = app(raw);
    if (a && !seen.has(a.id)) {
      seen.add(a.id);
      apps.push(a);
    }
  }
  return {
    apps,
    failed: Array.isArray(value.errors) ? value.errors.length : 0,
    truncated: value.truncated === true,
    reason: str(value.reason, MAX_TEXT),
  };
}

/** get_app_icons' result as runtime id -> data: URI; well-formed image data URIs only. */
export function iconsOf(value: unknown): Map<string, string> {
  const icons = new Map<string, string>();
  if (!isObject(value) || !Array.isArray(value.icons)) return icons;
  for (const raw of value.icons) {
    if (!isObject(raw) || typeof raw.runtime_id !== "string" || !UUID.test(raw.runtime_id)) continue;
    const icon = raw.icon;
    if (typeof icon === "string" && icon.length <= MAX_ICON_CHARS && DATA_ICON.test(icon)) icons.set(raw.runtime_id, icon);
  }
  return icons;
}

/** Whether a row opens: ready and carrying a usable URL. */
export const openable = (a: PickerApp): a is PickerApp & { url: string } => a.status === "ready" && !!a.url;

// Same palette and hash as the portal launcher (apps/workspaces/src/app/apps/page.tsx),
// so an app keeps its badge colour across both.
const MONOGRAM_COLORS = ["#2563eb", "#7c3aed", "#0891b2", "#059669", "#d97706", "#dc2626", "#db2777", "#4f46e5"];

export function monogram(name: string): { initials: string; color: string } {
  const [first = "?", second] = name.trim().split(/[\s/_-]+/).filter(Boolean);
  const initials = (second ? first.charAt(0) + second.charAt(0) : first.slice(0, 2)).toUpperCase();
  let hash = 0;
  for (const ch of name) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0;
  return { initials, color: MONOGRAM_COLORS[hash % MONOGRAM_COLORS.length] ?? "#2563eb" };
}

const STATUS_NOTE: Record<string, string> = {
  ready: "", provisioning: "Starting…", pending: "Starting…", starting: "Starting…", stopping: "Stopping…",
  stopped: "Hibernated", paused: "Paused", error: "Error", terminating: "Deleting…",
};

/** The note shown beside a name; "" for a ready app. */
export function statusNote(a: PickerApp): string {
  if (a.status === "ready") return a.url ? "" : "No URL yet";
  return STATUS_NOTE[a.status] ?? a.status;
}

// -- start / stop -------------------------------------------------------------

export type Action = "start" | "stop";

const STARTABLE = new Set(["stopped", "paused"]);
const TRANSITIONAL = new Set(["provisioning", "pending", "starting", "stopping", "terminating"]);

/** The control a row offers: play for a stopped app, stop for a running one. */
export function actionFor(a: PickerApp): Action | null {
  if (!a.workspaceRef) return null;
  if (STARTABLE.has(a.status)) return "start";
  if (a.status === "ready") return "stop";
  return null;
}

/** Whether the app is between states (the list is re-read until it settles). */
export const isTransitional = (a: PickerApp): boolean => TRANSITIONAL.has(a.status);

/** The status start_runtime / stop_runtime answered for this app, or null when the result is not readable. */
export function lifecycleOf(value: unknown, id: string): Pick<PickerApp, "status" | "statusMessage"> | null {
  if (!isObject(value) || !isObject(value.runtime)) return null;
  const rt = value.runtime;
  if (rt.id !== id || typeof rt.status !== "string" || !TOKEN.test(rt.status)) return null;
  return { status: rt.status, statusMessage: str(rt.status_message, MAX_TEXT) };
}

/** A new app list with one app's status replaced; the input is not modified. */
export function withStatus(apps: readonly PickerApp[], id: string, next: Pick<PickerApp, "status" | "statusMessage">): PickerApp[] {
  return apps.map((a) => (a.id === id ? { ...a, status: next.status, statusMessage: next.statusMessage } : a));
}

/**
 * Icons are only fetched for running apps, so a newer answer adds to the older
 * map instead of replacing it: an app that was just stopped keeps its logo,
 * shown greyed out. Returns a new map.
 */
export function mergeIcons(older: ReadonlyMap<string, string>, newer: ReadonlyMap<string, string>): Map<string, string> {
  return new Map([...older, ...newer]);
}
