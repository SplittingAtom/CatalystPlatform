"use client";

/** Event Hub Console client: the event catalog, the filter trial and test
 * event, the Cascade lookup and the Firehose stream list. Everything goes
 * through /bff. */

import { bff } from "./session";

// ── Catalog (CAT-398) ───────────────────────────────────────────────────────

export interface EventTypeSummary {
  event_type: string;
  stream: string;
  description: string;
  audience: "stream_readers" | "workspace_members" | "super_admins";
  deprecated: boolean;
  replaced_by: string | null;
  can_read: boolean;
}
interface FieldSchema {
  type: string | string[];
  description: string;
  items?: { type: string };
}
export interface EventTypeDetail extends EventTypeSummary {
  source: string;
  published_by: "platform" | "clients";
  subject: { type: string; description: string };
  data_schema: { properties: Record<string, FieldSchema>; required: string[] };
  sample: Record<string, unknown>;
}

export const getCatalog = () =>
  bff<{ event_types: EventTypeSummary[] }>("/event-hub/catalog").then((r) => r.event_types);

export const getEventType = (eventType: string) =>
  bff<{ event_types: EventTypeDetail[] }>(
    `/event-hub/catalog?event_type=${encodeURIComponent(eventType)}`,
  ).then((r) => r.event_types[0]);

export interface FieldRow { name: string; type: string; optional: boolean; description: string }

/** The schema of an event's `data` as table rows. */
export function fieldRows(schema: EventTypeDetail["data_schema"]): FieldRow[] {
  return Object.entries(schema.properties).map(([name, f]) => {
    const kinds = Array.isArray(f.type) ? f.type : [f.type];
    return {
      name,
      type: kinds.map((k) => (k === "array" && f.items ? `${f.items.type}[]` : k)).join(" or "),
      optional: !schema.required.includes(name),
      description: f.description,
    };
  });
}

/** Case-insensitive match on type, stream and description, grouped by stream. */
export function groupByStream(entries: EventTypeSummary[], query: string): Array<[string, EventTypeSummary[]]> {
  const q = query.trim().toLowerCase();
  const groups = new Map<string, EventTypeSummary[]>();
  for (const e of entries) {
    if (q && !`${e.event_type} ${e.stream} ${e.description}`.toLowerCase().includes(q)) continue;
    groups.set(e.stream, [...(groups.get(e.stream) ?? []), e]);
  }
  return [...groups].sort(([a], [b]) => a.localeCompare(b));
}

// ── Trying a filter or a subscription (CAT-398) ─────────────────────────────

export const FILTER_KEYS = [
  "subject_identifier", "subject_catalog", "subject_namespace", "subject_type",
] as const;
export type SubjectFilters = Partial<Record<(typeof FILTER_KEYS)[number], string>>;

export interface TrialEvent {
  entry_id: string;
  stream: string;
  event_type?: string;
  timestamp?: string;
  subject?: { identifier?: string };
}
export interface TrialResult {
  hours: number;
  considered: number;
  matched: number;
  streams: Array<{ stream: string; considered: number; matched: number; complete: boolean }>;
  events: TrialEvent[];
}

export const tryFilter = (stream: string, eventType: string, filters: SubjectFilters, hours: number) =>
  bff<TrialResult>("/event-hub/filter-trial", {
    method: "POST",
    body: JSON.stringify({
      streams: [stream],
      event_types: [eventType],
      filters: Object.fromEntries(Object.entries(filters).filter(([, v]) => v?.trim())),
      hours,
    }),
  });

export interface Subscription {
  id: string;
  delivery: "sse" | "webhook" | "consumer_group";
  streams: string[];
  event_types: string[] | null;
  webhook_url: string | null;
  consumer_group: string | null;
  is_active: boolean;
}

export const listSubscriptions = () =>
  bff<{ subscriptions: Subscription[] }>("/event-hub/subscriptions").then((r) => r.subscriptions);

/** The caller's subscriptions that a test event of this type can be sent to.
 * The API decides; this only leaves out what it would refuse. */
export function testableSubscriptions(subs: Subscription[], entry: EventTypeSummary): Subscription[] {
  return subs.filter((s) =>
    s.is_active && s.delivery !== "sse"
    && (s.streams.includes(entry.stream)
      || (s.delivery === "consumer_group" && s.streams.includes("events:all")))
    && (!s.event_types?.length || s.event_types.includes(entry.event_type)));
}

export const subscriptionLabel = (s: Subscription) =>
  s.delivery === "webhook" ? `Webhook ${s.webhook_url}` : `Consumer group ${s.consumer_group}`;

export interface TestEventResult { entry_id: string; delivery: string; passes_filters: boolean }

export const sendTestEvent = (subscriptionId: string, eventType: string) =>
  bff<TestEventResult>(`/event-hub/subscriptions/${encodeURIComponent(subscriptionId)}/test`, {
    method: "POST",
    body: JSON.stringify({ event_type: eventType }),
  });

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
  "events:storage", "events:system",
];
