"use client";

/** Event Hub Console client (spec 0caa3c5e P3). Everything goes through /bff. */

import { bff } from "./session";

// ── Reaction types (mirror models/reactions.py) ─────────────────────────────

export type ReactionStatus = "draft" | "armed" | "disarmed" | "tripped";

export interface ReactionMatch {
  streams: string[];
  event_types: string[];
  subject_glob?: string | null;
  actor_filter?: string | null;
}

export interface ReactionRuntime {
  container_slug: string;
  model?: string | null;
  timeout_seconds: number;
}

export interface ReactionDispatch {
  prompt_template: string;
  runtime: ReactionRuntime;
}

export interface ReactionGuardrails {
  dedupe_key?: string | null;
  dedupe_window_seconds: number;
  max_concurrency: number;
  rate_limit_per_min: number;
  budget_tokens?: number | null;
  budget_minutes?: number | null;
  dead_man: boolean;
}

export interface Reaction {
  id: string;
  name: string;
  description?: string | null;
  match: ReactionMatch;
  dispatch: ReactionDispatch;
  guardrails: ReactionGuardrails;
  status: ReactionStatus;
  disarmed_reason?: string | null;
  spawn_count: number;
  last_triggered_at?: string | null;
  owner_id: string;
  owner_name?: string | null;
  created_at: string;
  updated_at: string;
}

export interface ReactionCreate {
  name: string;
  description?: string;
  match: ReactionMatch;
  dispatch: ReactionDispatch;
  guardrails?: Partial<ReactionGuardrails>;
}

export const listReactions = () => bff<Reaction[]>("/reactions");
export const getReaction = (id: string) => bff<Reaction>(`/reactions/${id}`);
export const createReaction = (body: ReactionCreate) =>
  bff<Reaction>("/reactions", { method: "POST", body: JSON.stringify(body) });
export const updateReaction = (id: string, body: Partial<ReactionCreate>) =>
  bff<Reaction>(`/reactions/${id}`, { method: "PATCH", body: JSON.stringify(body) });
export const armReaction = (id: string) =>
  bff<Reaction>(`/reactions/${id}/arm`, { method: "POST", body: "{}" });
export const disarmReaction = (id: string) =>
  bff<Reaction>(`/reactions/${id}/disarm`, { method: "POST", body: "{}" });
export const deleteReaction = (id: string) =>
  bff<void>(`/reactions/${id}`, { method: "DELETE" });

export interface DryRunMatch {
  stream: string;
  event_type: string;
  timestamp: string;
  correlation_id: string;
  subject: string;
  actor: { type: string; name: string };
  rendered_prompt: string;
  missing_fields: string[];
}
export interface DryRunResult {
  reaction_id: string;
  reaction_name: string;
  scanned: number;
  would_spawn: number;
  note: string;
  matches: DryRunMatch[];
}
export const dryRunReaction = (id: string, perStream = 500) =>
  bff<DryRunResult>(`/reactions/${id}/dry-run?per_stream=${perStream}`, { method: "POST", body: "{}" });

export interface ReactionUsage {
  reaction_id: string;
  runtime_count: number;
  total_runtime_minutes: number;
  total_tokens: { requests: number; prompt_tokens: number; completion_tokens: number; total_tokens: number };
  runtimes: Array<{
    runtime_id: string; slug: string; state: string | null; exit_code: number | null;
    runtime_minutes: number; correlation_id: string | null;
    tokens: { total_tokens: number; requests: number };
  }>;
}
export const reactionUsage = (id: string) => bff<ReactionUsage>(`/reactions/${id}/usage`);

// ── Cascade (durable event log) ─────────────────────────────────────────────

export interface CascadeResult {
  correlation_id: string;
  hops: unknown[];
  source?: string;
  query?: string;
  result?: {
    schema?: Array<{ name: string; type: string }>;
    data?: Record<string, unknown[]>;
    row_count?: number;
  };
}
export const getCascade = (correlationId: string) =>
  bff<CascadeResult>(`/event-hub/cascade/${encodeURIComponent(correlationId)}`);

// ── Known streams for the firehose rail ─────────────────────────────────────

export const KNOWN_STREAMS = [
  "events:all", "events:catalog", "events:schema", "events:query",
  "events:ingestion", "events:compute", "events:models", "events:config",
  "events:storage", "events:system", "agents:results",
];
