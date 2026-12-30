"use client";

/** Event Hub Console client: the Cascade lookup and the Firehose stream list.
 * Everything goes through /bff. */

import { bff } from "./session";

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
