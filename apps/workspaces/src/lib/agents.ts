/**
 * Typed BFF client + pure helpers for the Agents section (spec fc2ee8af D10).
 * Every call goes browser → BFF `/agents/*` → compute; the BFF forwards the
 * Catalyst bearer and relays compute's status codes, so 403/404 here mean
 * "not your pod / not your session" (tenancy is enforced server-side).
 */

import { ApiError, authedBffFetch, bff } from "./session";
import type { RecordMessage } from "./turn-reducer";

export interface AgentRuntime {
  id: string;
  slug: string;
  status: string;
  workspace_ref?: string | null;
}

export interface AgentDefinition {
  id: string;
  scope: "personal" | "workspace" | "gallery";
  slug: string;
  version: number;
  frontmatter: { name?: string; description?: string; model?: string; icon?: string; approval?: string } & Record<string, unknown>;
  system_prompt?: string;
  markdown?: string;
  source?: string;
  user_id?: string | null;
  owner_ref?: string | null;
  deprecated_at?: string | null;
  lineage?: Record<string, unknown>;
}

export interface DefinitionBody {
  slug?: string;
  frontmatter: Record<string, unknown>;
  system_prompt: string;
}

export const getDefinition = (id: string, workspaceRef: string, version?: number) =>
  bff<AgentDefinition>(`/agents/definitions/${enc(id)}?workspace_ref=${enc(workspaceRef)}${version ? `&version=${version}` : ""}`);

export const createDefinition = (workspaceRef: string, body: DefinitionBody, scope: "personal" | "workspace" = "personal") =>
  bff<AgentDefinition>("/agents/definitions", { method: "POST", body: JSON.stringify({ workspace_ref: workspaceRef, scope, ...body }) });

export const newDefinitionVersion = (id: string, workspaceRef: string, body: Omit<DefinitionBody, "slug">) =>
  bff<AgentDefinition>(`/agents/definitions/${enc(id)}?workspace_ref=${enc(workspaceRef)}`, { method: "PUT", body: JSON.stringify(body) });

export const publishDefinition = (id: string, workspaceRef: string) =>
  bff<AgentDefinition>(`/agents/definitions/${enc(id)}/publish`, { method: "POST", body: JSON.stringify({ workspace_ref: workspaceRef }) });

// ── skills (D6) ────────────────────────────────────────────────────────────
export interface SkillRow {
  id: string;
  scope: "personal" | "workspace" | "catalog";
  slug: string;
  version: number;
  name: string;
  description: string;
  frontmatter: Record<string, unknown>;
  bundle_ref: string | null;
  source: string;
  created_by?: string | null;
  created_at: string;
  deprecated_at?: string | null;
  /** Every version row of this family (enabled_skills may hold any of them). */
  family_ids?: string[];
}
export type SkillFiles = Record<string, string>;

/** SKILL.md declared `metadata.catalyst.default_enabled: true`: on for everyone until they turn it off. */
export const isSkillDefaultOn = (skill: Pick<SkillRow, "frontmatter">): boolean => skill.frontmatter?.default_enabled === true;

/** A family counts as enabled when any of its version ids is in the user's list — or when it is
 * default-on and no version id is in the user's disabled list. */
export const isSkillEnabled = (skill: SkillRow, enabledIds: readonly string[], disabledIds: readonly string[] = []): boolean => {
  const family = skill.family_ids ?? [skill.id];
  if (family.some((id) => enabledIds.includes(id))) return true;
  return isSkillDefaultOn(skill) && !family.some((id) => disabledIds.includes(id));
};

/** The next disabled-id list after toggling a default-on family: off adds the latest id, on drops every version id. */
export function toggleDisabledSkillIds(disabledIds: readonly string[], skill: SkillRow, on: boolean): string[] {
  const family = new Set(skill.family_ids ?? [skill.id]);
  const rest = disabledIds.filter((id) => !family.has(id));
  return on ? rest : [...rest, skill.id];
}

/** The next enabled-id list after toggling one family: enabling adds the latest id, disabling drops every version id. */
export function toggleSkillIds(enabledIds: readonly string[], skill: SkillRow, on: boolean): string[] {
  const family = new Set(skill.family_ids ?? [skill.id]);
  const rest = enabledIds.filter((id) => !family.has(id));
  return on ? [...rest, skill.id] : rest;
}

export const listSkills = (workspaceRef: string) =>
  bff<{ skills: SkillRow[] }>(`/agents/skills?workspace_ref=${enc(workspaceRef)}`).then((r) => r.skills);
export const getSkill = (id: string, workspaceRef: string) =>
  bff<SkillRow & { files: SkillFiles }>(`/agents/skills/${enc(id)}?workspace_ref=${enc(workspaceRef)}`);
export const createSkill = (workspaceRef: string, slug: string, files: SkillFiles, scope: "personal" | "workspace" = "personal") =>
  bff<SkillRow>("/agents/skills", { method: "POST", body: JSON.stringify({ workspace_ref: workspaceRef, scope, slug, files }) });
export const newSkillVersion = (id: string, workspaceRef: string, files: SkillFiles) =>
  bff<SkillRow>(`/agents/skills/${enc(id)}?workspace_ref=${enc(workspaceRef)}`, { method: "PUT", body: JSON.stringify({ files }) });
export const deprecateSkill = (id: string, workspaceRef: string) =>
  bff<SkillRow>(`/agents/skills/${enc(id)}/deprecate`, { method: "POST", body: JSON.stringify({ workspace_ref: workspaceRef }) });

/** The latest live version per (scope, slug), finest scope first within a slug. */
/** The slug a forked copy starts with: a personal/workspace slug may not shadow a catalog one (compute 409s). */
export function forkSkillSlug(slug: string): string {
  return `${slug}-copy`.slice(0, 64);
}

export function effectiveSkills(rows: readonly SkillRow[]): SkillRow[] {
  const rank = { personal: 0, workspace: 1, catalog: 2 } as const;
  const latest = new Map<string, SkillRow>();
  for (const r of rows) {
    if (r.deprecated_at) continue;
    const key = `${r.scope}/${r.slug}`;
    const cur = latest.get(key);
    if (!cur || r.version > cur.version) latest.set(key, r);
  }
  return [...latest.values()].sort((a, b) => a.name.localeCompare(b.name) || rank[a.scope] - rank[b.scope]);
}

// ── settings (D8) ──────────────────────────────────────────────────────────
export type SettingsSource = "platform" | "workspace" | "user_global" | "user_workspace";
export interface EffectiveField { value: unknown; source: SettingsSource }
export interface EffectiveSettings {
  workspace_ref: string;
  fields: Record<string, EffectiveField>;
  precedence: SettingsSource[];
}
export interface SettingsPatch {
  default_agent_id?: string | null;
  default_model?: string | null;
  approval_mode?: "ask-on-write" | "ask-all" | "auto" | null;
  enabled_skills?: string[] | null;
  disabled_skills?: string[] | null;
  enabled_connections?: string[] | null;
}

// ── Memory files (D11) ───────────────────────────────────────────────────────
export const MEMORY_INDEX_PATH = "MEMORY.md";
export const MAX_INDEX_LINES = 200;
export interface MemoryFileView { path: string; version: number; size_bytes: number | null; updated_by: "user" | "agent"; updated_at: string; content: string | null }
export interface MemoryListing { workspace_ref: string; index_path: string; max_index_lines: number; files: MemoryFileView[] }

export const listMemory = (workspaceRef: string) => bff<MemoryListing>(`/agents/memory?workspace_ref=${enc(workspaceRef)}`);
export const putMemory = (path: string, workspaceRef: string, content: string, expectedVersion: number) =>
  bff<MemoryFileView & { pushed_to_pod: boolean }>(`/agents/memory/${path.split("/").map(enc).join("/")}?workspace_ref=${enc(workspaceRef)}`, { method: "PUT", body: JSON.stringify({ content, expected_version: expectedVersion }) });

/** Lines as a user counts them (every line separator, like Python's splitlines; a trailing one adds none). */
export function indexLineCount(text: string): number {
  if (!text) return 0;
  const parts = text.split(/\r\n|[\n\r\u2028\u2029\x0b\x0c\x85\x1c\x1d\x1e]/);
  if (parts[parts.length - 1] === "") parts.pop();
  return parts.length;
}

/** Client-side mirror of the index cap so the editor can warn before the server's 422. */
export function indexCapMessage(path: string, text: string): string | null {
  if (path !== MEMORY_INDEX_PATH) return null;
  const n = indexLineCount(text);
  return n > MAX_INDEX_LINES ? `MEMORY.md has ${n} lines; the index is capped at ${MAX_INDEX_LINES} lines — move detail into a topic file` : null;
}

export function isTopicPath(path: string): boolean {
  return /^topics\/[A-Za-z0-9][A-Za-z0-9._-]{0,127}\.md$/.test(path) && !path.includes("..");
}

// ── MCP connections (D7) ─────────────────────────────────────────────────────
export type McpAuthKind = "oauth" | "api_key" | "none";
export type McpConnectionStatus = "connected" | "needs_reconsent" | "revoked" | "error";
export interface McpToolRisk { readOnly: boolean; destructive: boolean; openWorld: boolean; hintsPresent: boolean }
export interface McpConsentTool {
  name: string;
  description: string;
  risk: McpToolRisk;
  annotations: Record<string, unknown> | null;
  exposed: boolean;
  changed: boolean;
  added: boolean;
}
export interface McpConsent {
  tools_hash: string;
  tools: McpConsentTool[];
  default_exposed: string[];
  changed: string[];
  added: string[];
  removed: string[];
}
export interface McpConnection {
  id: string;
  registration_id: string;
  status: McpConnectionStatus;
  has_access_token: boolean;
  has_refresh_token: boolean;
  has_api_key: boolean;
  scopes: string[];
  expires_at: string | null;
  consented_tools_hash: string | null;
  exposed_tools: string[];
}
export interface McpRegistration {
  id: string;
  scope: "workspace" | "personal";
  owner_ref: string;
  workspace_ref: string;
  name: string;
  url: string;
  auth_kind: McpAuthKind;
  tools_hash: string | null;
  tool_count: number;
  connection: McpConnection | null;
}
export interface McpConnectionView extends McpConnection {
  registration: { id: string; name: string; url: string; auth_kind: McpAuthKind; scope: string; tools_hash: string | null } | null;
  consent: McpConsent;
}
export interface McpConnectReply { connection: McpConnection; consent: McpConsent }

export const listMcpRegistrations = (workspaceRef: string) =>
  bff<{ registrations: McpRegistration[] }>(`/agents/mcp/registrations?workspace_ref=${enc(workspaceRef)}`).then((r) => r.registrations);
export const registerMcpServer = (workspaceRef: string, body: { name: string; url: string; auth_kind: McpAuthKind; scope: "workspace" | "personal" }) =>
  bff<McpRegistration>("/agents/mcp/registrations", { method: "POST", body: JSON.stringify({ workspace_ref: workspaceRef, ...body }) });
export const deleteMcpRegistration = (id: string, workspaceRef: string) =>
  bff<void>(`/agents/mcp/registrations/${enc(id)}`, { method: "DELETE", body: JSON.stringify({ workspace_ref: workspaceRef }) });
export const connectMcpApiKey = (id: string, workspaceRef: string, apiKey: string, header: "Authorization" | "X-API-Key" = "Authorization") =>
  bff<McpConnectReply>(`/agents/mcp/registrations/${enc(id)}/connect/api-key`, { method: "POST", body: JSON.stringify({ workspace_ref: workspaceRef, api_key: apiKey, header }) });
export const startMcpOAuth = (id: string, workspaceRef: string, scope?: string) =>
  bff<{ authorize_url: string; state: string; issuer: string; scope: string | null }>(`/agents/mcp/registrations/${enc(id)}/connect/oauth/start`, { method: "POST", body: JSON.stringify({ workspace_ref: workspaceRef, ...(scope ? { scope } : {}) }) });
export const completeMcpOAuth = (id: string, workspaceRef: string, state: string, code: string, iss?: string | null) =>
  bff<McpConnectReply>(`/agents/mcp/registrations/${enc(id)}/connect/oauth/callback`, { method: "POST", body: JSON.stringify({ workspace_ref: workspaceRef, state, code, ...(iss ? { iss } : {}) }) });
export const listMcpConnections = (workspaceRef: string) =>
  bff<{ connections: McpConnectionView[] }>(`/agents/mcp/connections?workspace_ref=${enc(workspaceRef)}`).then((r) => r.connections);
export const consentMcp = (id: string, workspaceRef: string, toolsHash: string, exposedTools?: string[]) =>
  bff<McpConnectReply>(`/agents/mcp/connections/${enc(id)}/consent`, { method: "POST", body: JSON.stringify({ workspace_ref: workspaceRef, tools_hash: toolsHash, ...(exposedTools ? { exposed_tools: exposedTools } : {}) }) });
export const recheckMcp = (id: string, workspaceRef: string) =>
  bff<McpConnectReply & { changed: boolean }>(`/agents/mcp/connections/${enc(id)}/recheck`, { method: "POST", body: JSON.stringify({ workspace_ref: workspaceRef }) });
export const revokeMcp = (id: string, workspaceRef: string) =>
  bff<void>(`/agents/mcp/connections/${enc(id)}`, { method: "DELETE", body: JSON.stringify({ workspace_ref: workspaceRef }) });

/** The next enabled-connection list after toggling one connection. `known` (the caller's current connection
 *  ids) prunes ids of connections that no longer exist, which the server would otherwise reject as stale. */
export function toggleConnectionIds(enabledIds: readonly string[], connectionId: string, on: boolean, known?: readonly string[]): string[] {
  const keep = known ? new Set(known) : null;
  const rest = enabledIds.filter((id) => id !== connectionId && (!keep || keep.has(id)));
  return on ? [...rest, connectionId] : rest;
}

/** What the OAuth callback page needs to finish a flow started on the connections page. */
export interface PendingOAuth { registration_id: string; workspace_ref: string; state: string; name: string }
export const PENDING_OAUTH_KEY = "foundry.mcp.oauth";
export function readPendingOAuth(raw: string | null): PendingOAuth | null {
  if (!raw) return null;
  try {
    const v = JSON.parse(raw) as Partial<PendingOAuth>;
    return v && typeof v.registration_id === "string" && typeof v.workspace_ref === "string" && typeof v.state === "string"
      ? { registration_id: v.registration_id, workspace_ref: v.workspace_ref, state: v.state, name: typeof v.name === "string" ? v.name : "" }
      : null;
  } catch {
    return null;
  }
}

/** Human label + tone for a connection row. */
export function connectionBadge(c: McpConnection | null | undefined): { label: string; tone: "success" | "warning" | "error" | "neutral" } {
  if (!c) return { label: "not connected", tone: "neutral" };
  if (c.status === "needs_reconsent") return { label: "needs re-consent", tone: "warning" };
  if (c.status === "error") return { label: "error", tone: "error" };
  if (c.status === "revoked") return { label: "revoked", tone: "neutral" };
  return c.consented_tools_hash ? { label: `connected · ${c.exposed_tools.length} tool${c.exposed_tools.length === 1 ? "" : "s"} exposed`, tone: "success" } : { label: "connected · consent pending", tone: "warning" };
}

/** Risk label for one tool, mirroring the pod policy (unannotated = destructive + open-world). */
export function toolRiskLabel(risk: McpToolRisk): { label: string; cls: string } {
  if (risk.readOnly) return { label: "read-only", cls: "text-status-success" };
  if (!risk.hintsPresent) return { label: "unannotated · treated as destructive", cls: "text-status-error" };
  return { label: `${risk.destructive ? "destructive" : "write"}${risk.openWorld ? " · open-world" : ""}`, cls: "text-status-warning" };
}

export const getEffectiveSettings = (workspaceRef: string) =>
  bff<EffectiveSettings>(`/agents/settings/effective?workspace_ref=${enc(workspaceRef)}`);

/** User-level settings: `workspaceRef` null = the user-global level, else the per-workspace override. */
export const putUserSettings = (workspaceRef: string | null, patch: SettingsPatch) =>
  bff<Record<string, unknown>>(`/agents/settings/user${workspaceRef ? `?workspace_ref=${enc(workspaceRef)}` : ""}`, { method: "PUT", body: JSON.stringify(patch) });

/** One user level as stored (`{level, workspace_ref, settings}` on the wire); the settings map, or null when nothing is set there. */
export const getUserSettings = (workspaceRef: string | null) =>
  bff<{ level: string; workspace_ref: string | null; settings: Record<string, unknown> }>(`/agents/settings/user${workspaceRef ? `?workspace_ref=${enc(workspaceRef)}` : ""}`)
    .then((r) => (r.settings && Object.values(r.settings).some((v) => v != null) ? r.settings : null));

export interface AgentSession {
  id: string;
  title: string | null;
  created_at: string;
  last_turn_at?: string | null;
  agent_definition_id?: string | null;
  agent_version?: number | null;
  status?: string;
  forked_from_message_id?: string | null;
}

export interface SessionListResponse {
  sessions: AgentSession[];
  agent_status: string;
}

export interface SessionDetail extends AgentSession {
  messages: RecordMessage[];
  has_more: boolean;
  next_seq: number;
}

const enc = encodeURIComponent;

/** Read-only: the caller's pod for the Workspace, or null. Browsing never provisions (D4). */
export const lookupAgent = (workspaceRef: string) =>
  bff<{ runtime: AgentRuntime | null }>(`/agents/lookup?workspace_ref=${enc(workspaceRef)}`).then((r) => r.runtime);

/** Find-or-create the pod — only from an explicit action (new session / first send). */
export interface SkillSyncReport { runtime_id: string; created: string[]; updated: string[]; skipped: Array<{ slug: string; reason: string }> }
/** Import skills the agent wrote on its pod (needs an awake pod; 409 when hibernated). */
export const syncPodSkills = (agentId: string) =>
  bff<SkillSyncReport>(`/agents/${enc(agentId)}/skills/sync`, { method: "POST" });

export const ensureAgent = (workspaceRef: string) =>
  bff<{ runtime: AgentRuntime; created: boolean }>("/agents/ensure", { method: "POST", body: JSON.stringify({ workspace_ref: workspaceRef }) })
    .then((r) => r.runtime);

export const listDefinitions = (workspaceRef: string) =>
  bff<{ definitions: AgentDefinition[] }>(`/agents/definitions?workspace_ref=${enc(workspaceRef)}`);

export const listSessions = (agentId: string, limit = 50) =>
  bff<SessionListResponse>(`/agents/${enc(agentId)}/sessions?limit=${limit}`);

/** Full-text hits are message rows (compute `agent_messages`), each naming its session. */
export interface SearchHit {
  session_id: string;
  id?: string;
  seq?: number;
  kind?: string;
  content?: Record<string, unknown>;
}

export const searchSessions = (agentId: string, q: string, limit = 100) =>
  bff<{ query: string; hits: SearchHit[] }>(`/agents/${enc(agentId)}/sessions/search?q=${enc(q)}&limit=${limit}`).then((r) => r.hits);

/** The sessions (in list order) that a search hit; a search with no hits shows none. */
export function matchSessions<T extends { id: string }>(sessions: readonly T[], hits: readonly SearchHit[]): T[] {
  const ids = new Set(hits.map((h) => h.session_id));
  return sessions.filter((s) => ids.has(s.id));
}

export const getSession = (agentId: string, sessionId: string) =>
  bff<SessionDetail>(`/agents/${enc(agentId)}/sessions/${enc(sessionId)}`);

export const createSession = (agentId: string, agent: Record<string, unknown> = {}) =>
  bff<AgentSession>(`/agents/${enc(agentId)}/sessions`, { method: "POST", body: JSON.stringify({ agent }) });

/** A child session sharing the parent's history up to `fromMessageId` (D4); the parent is untouched. */
export const forkSession = (agentId: string, sessionId: string, fromMessageId?: string, title?: string) =>
  bff<AgentSession>(`/agents/${enc(agentId)}/sessions/${enc(sessionId)}/fork`, {
    method: "POST", body: JSON.stringify({ ...(fromMessageId ? { from_message_id: fromMessageId } : {}), ...(title ? { title } : {}) }),
  });

export const respond = (agentId: string, sessionId: string, body: Record<string, unknown>) =>
  bff<Record<string, unknown>>(`/agents/${enc(agentId)}/sessions/${enc(sessionId)}/responses`, { method: "POST", body: JSON.stringify(body) });

export interface ArtifactRow {
  message_id: string; seq: number; created_at: string; blob_ref: string | null;
  tool_call_id?: string | null; kind: string; title: string; bytes: number; language?: string | null;
}

export const listArtifacts = (agentId: string, sessionId: string) =>
  bff<{ session_id: string; artifacts: ArtifactRow[] }>(`/agents/${enc(agentId)}/sessions/${enc(sessionId)}/artifacts`).then((r) => r.artifacts);

export const artifactBlobPath = (agentId: string, sessionId: string, messageId: string) =>
  `/agents/${enc(agentId)}/sessions/${enc(sessionId)}/messages/${enc(messageId)}/blob`;

/** The artifact body (served as text by the API; rendered only inside the sandboxed frame). */
export async function fetchArtifactBody(agentId: string, sessionId: string, messageId: string): Promise<string> {
  const resp = await authedBffFetch(artifactBlobPath(agentId, sessionId, messageId));
  if (!resp.ok) throw new ApiError(`artifact body unavailable (${resp.status})`, resp.status);
  return resp.text();
}

export const turnPath = (agentId: string, sessionId: string) => `/agents/${enc(agentId)}/sessions/${enc(sessionId)}/turns`;

const SESSION_ID_RE = /^(?:[0-9a-f]{32}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$/i;

/** Session ids come from the URL: only compute-minted shapes are accepted. */
export const isSessionId = (value: string | null | undefined): value is string => typeof value === "string" && SESSION_ID_RE.test(value);

// ── pure helpers ───────────────────────────────────────────────────────────

export type Presence = { label: "awake" | "hibernated" | "waking" | "error" | "unknown"; dot: "success" | "neutral" | "info" | "error"; pulse: boolean };

/** Runtime status → rail indicator. `stopped` is a hibernated pod (PVC kept, wakes on the next turn). */
export function agentPresence(status: string | undefined | null): Presence {
  switch (status) {
    case "ready":
      return { label: "awake", dot: "success", pulse: false };
    case "stopped":
      return { label: "hibernated", dot: "neutral", pulse: false };
    case "provisioning":
    case "starting":
    case "pending":
      return { label: "waking", dot: "info", pulse: true };
    case "error":
      return { label: "error", dot: "error", pulse: false };
    default:
      return { label: "unknown", dot: "neutral", pulse: false };
  }
}

export function sessionLabel(s: Pick<AgentSession, "id" | "title" | "created_at">): string {
  if (s.title && s.title.trim()) return s.title;
  const d = new Date(s.created_at);
  const when = Number.isNaN(d.getTime()) ? s.id.slice(0, 8) : d.toISOString().slice(0, 16).replace("T", " ");
  return `Session · ${when}`;
}

const SCOPE_RANK: Record<AgentDefinition["scope"], number> = { personal: 0, workspace: 1, gallery: 2 };

/** The rail shows the effective set: latest live version per (scope, slug), finest scope first, then by name. */
export function effectiveDefinitions(rows: readonly AgentDefinition[]): AgentDefinition[] {
  const latest = new Map<string, AgentDefinition>();
  for (const d of rows) {
    if (d.deprecated_at) continue;
    const key = `${d.scope}/${d.slug}`;
    const current = latest.get(key);
    if (!current || d.version > current.version) latest.set(key, d);
  }
  return [...latest.values()].sort((x, y) =>
    definitionName(x).localeCompare(definitionName(y)) || SCOPE_RANK[x.scope] - SCOPE_RANK[y.scope]);
}

export function definitionName(d: AgentDefinition): string {
  return (typeof d.frontmatter?.name === "string" && d.frontmatter.name) || d.slug;
}
