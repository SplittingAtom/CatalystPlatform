/**
 * Agent editor model (spec fc2ee8af D5 / ticket 5afdf9e0): a flat form draft,
 * client-side validation that mirrors the control plane's `AgentFrontmatter`
 * and `DefinitionIn` rules so mistakes show inline before any request, and the
 * draft ↔ API payload / definition conversions. Pure functions only.
 */

import type { AgentDefinition } from "./agents";

export type ApprovalMode = "ask-on-write" | "ask-all" | "auto";
export const APPROVAL_MODES: readonly ApprovalMode[] = ["ask-on-write", "ask-all", "auto"];

export interface AgentDraft {
  slug: string;
  name: string;
  description: string;
  model: string;
  /** Comma/newline separated references (skills, MCP server ids). */
  skills: string;
  /** D6: load only the agent's own skills (user-enabled ones are left out). */
  skillsExclusive: boolean;
  mcpServers: string;
  /** One glob per line. */
  toolsAllow: string;
  toolsDeny: string;
  approval: ApprovalMode;
  icon: string;
  prompt: string;
}

export const LIMITS = { name: 120, description: 2000, model: 128, icon: 64, prompt: 100_000, skills: 100, mcpServers: 50, tools: 200, slug: 128 } as const;
export const SLUG_RE = /^[a-z0-9][a-z0-9_-]{0,127}$/;
const REF_RE = /^[A-Za-z0-9_.:-]{1,128}$/;
const DEFAULT_MODEL = "catalyst/code";

export function emptyDraft(): AgentDraft {
  return { slug: "", name: "", description: "", model: DEFAULT_MODEL, skills: "", skillsExclusive: false, mcpServers: "", toolsAllow: "", toolsDeny: "", approval: "ask-on-write", icon: "", prompt: "" };
}

const splitList = (text: string): string[] => text.split(/[\n,]/).map((s) => s.trim()).filter(Boolean);
/** Globs may contain commas (`read_{a,b}`): one per line, nothing else. */
const splitGlobs = (text: string): string[] => text.split("\n").map((s) => s.trim()).filter(Boolean);

export type DraftErrors = Partial<Record<keyof AgentDraft, string>>;

/** Inline errors keyed by field; empty when the draft is valid. `aliases` null = catalog unknown (skip the alias check). */
export function validateDraft(d: AgentDraft, aliases: readonly string[] | null): DraftErrors {
  const e: DraftErrors = {};
  if (!SLUG_RE.test(d.slug)) e.slug = "slug must be lowercase letters, digits, _ or -, start with a letter or digit, max 128";
  const name = d.name.trim(), model = d.model.trim(), description = d.description.trim();
  if (!name) e.name = "name is required";
  else if (name.length > LIMITS.name) e.name = `name must be at most ${LIMITS.name} characters`;
  if (description.length > LIMITS.description) e.description = `description must be at most ${LIMITS.description} characters`;
  if (!model) e.model = "model alias is required";
  else if (model.length > LIMITS.model) e.model = `model alias must be at most ${LIMITS.model} characters`;
  else if (aliases && !aliases.includes(model)) e.model = `model alias '${model}' is not in the gateway catalog`;
  const skills = splitList(d.skills);
  if (skills.length > LIMITS.skills || skills.some((s) => !REF_RE.test(s))) e.skills = "skills must be references like my-skill (letters, digits, _ . : -), at most 100";
  const servers = splitList(d.mcpServers);
  if (servers.length > LIMITS.mcpServers || servers.some((s) => !REF_RE.test(s))) e.mcpServers = "MCP servers must be ids like catalyst or srv:1, at most 50";
  for (const [key, text] of [["toolsAllow", d.toolsAllow], ["toolsDeny", d.toolsDeny]] as const) {
    if (splitGlobs(text).length > LIMITS.tools) e[key] = "one tool glob per line, at most 200";
  }
  if (!APPROVAL_MODES.includes(d.approval)) e.approval = "approval must be ask-on-write, ask-all or auto (there is no bypass)";
  if (d.icon.trim().length > LIMITS.icon) e.icon = `icon must be at most ${LIMITS.icon} characters`;
  if (d.prompt.length > LIMITS.prompt) e.prompt = `system prompt must be at most ${LIMITS.prompt} characters`;
  return e;
}

export interface DefinitionPayload {
  slug: string;
  frontmatter: Record<string, unknown>;
  system_prompt: string;
}

export function draftToPayload(d: AgentDraft): DefinitionPayload {
  return {
    slug: d.slug.trim(),
    frontmatter: {
      name: d.name.trim(), description: d.description.trim(), model: d.model.trim(),
      skills: splitList(d.skills), ...(d.skillsExclusive ? { skills_mode: "exclusive" } : {}), mcp_servers: splitList(d.mcpServers),
      tools: { allow: splitGlobs(d.toolsAllow), deny: splitGlobs(d.toolsDeny) },
      approval: d.approval, icon: d.icon.trim() || null,
    },
    system_prompt: d.prompt,
  };
}

type DefinitionLike = Pick<AgentDefinition, "slug" | "frontmatter"> & { system_prompt?: string };

const str = (v: unknown): string => (typeof v === "string" ? v : "");
const list = (v: unknown): string => (Array.isArray(v) ? v.map(String).join(", ") : "");
const lines = (v: unknown): string => (Array.isArray(v) ? v.map(String).join("\n") : "");

export function definitionToDraft(def: DefinitionLike): AgentDraft {
  const fm = def.frontmatter ?? {};
  const tools = (fm.tools ?? {}) as { allow?: unknown; deny?: unknown };
  const approval = APPROVAL_MODES.includes(fm.approval as ApprovalMode) ? (fm.approval as ApprovalMode) : "ask-on-write";
  return {
    slug: def.slug, name: str(fm.name), description: str(fm.description), model: str(fm.model) || DEFAULT_MODEL,
    skills: list(fm.skills), skillsExclusive: fm.skills_mode === "exclusive", mcpServers: list(fm.mcp_servers), toolsAllow: lines(tools.allow), toolsDeny: lines(tools.deny),
    approval, icon: str(fm.icon), prompt: def.system_prompt ?? "",
  };
}

export const isDirty = (a: AgentDraft, b: AgentDraft): boolean =>
  (Object.keys(a) as Array<keyof AgentDraft>).some((k) => a[k] !== b[k]);

/** A personal copy of a gallery/shared agent: unique slug + name suffix, everything else kept. */
export function forkDraft(def: DefinitionLike, suffix: string): AgentDraft {
  const base = definitionToDraft(def);
  const tag = suffix.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 32) || "copy";
  return { ...base, slug: `${base.slug}-${tag}`.slice(0, LIMITS.slug), name: `${base.name} (${suffix})`.slice(0, LIMITS.name) };
}
