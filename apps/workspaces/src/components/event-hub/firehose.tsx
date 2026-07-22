"use client";

/** Live SSE feed of Event Hub traffic, with a per-stream filter rail. */

import { useEffect, useMemo, useState } from "react";
import { Bot, Pause, Play, Radio, Search, X } from "lucide-react";
import { EmptyState } from "@catalyst/ui";
import { streamMetric } from "@/lib/metrics-stream";
import { ageFrom } from "@/lib/age";
import { KNOWN_STREAMS } from "@/lib/reactions";

const CAP = 200;
const ALL = "events:all";

interface ParsedActor { type?: string; name?: string; [k: string]: unknown; }
interface ParsedSubject { identifier?: string; [k: string]: unknown; }

interface ParsedEvent {
  id: string;
  event_type: string;
  source?: string;
  timestamp?: string;
  correlation_id?: string;
  stream: string;
  actor: ParsedActor | null;
  subject: ParsedSubject | null;
}

/** actor/subject/data arrive JSON-encoded as strings — parse defensively. */
function safeParse(v: unknown): unknown {
  if (typeof v !== "string" || v.length === 0) return null;
  try { return JSON.parse(v); } catch { return null; }
}

function parseFrame(frame: Record<string, unknown>): ParsedEvent {
  const id = typeof crypto !== "undefined" && crypto.randomUUID
    ? crypto.randomUUID()
    : `${Date.now()}-${Math.random()}`;
  return {
    id,
    event_type: typeof frame.event_type === "string" ? frame.event_type : "unknown",
    source: typeof frame.source === "string" ? frame.source : undefined,
    timestamp: typeof frame.timestamp === "string" ? frame.timestamp : undefined,
    correlation_id: typeof frame.correlation_id === "string" ? frame.correlation_id : undefined,
    stream: typeof frame.stream === "string" ? frame.stream : "events:system",
    actor: safeParse(frame.actor) as ParsedActor | null,
    subject: safeParse(frame.subject) as ParsedSubject | null,
  };
}

// Static class strings (not interpolated) so Tailwind's scanner picks them up.
const STREAM_STYLES: Record<string, string> = {
  "events:catalog": "border-chart-1 text-chart-1",
  "events:schema": "border-chart-4 text-chart-4",
  "events:query": "border-chart-3 text-chart-3",
  "events:ingestion": "border-chart-2 text-chart-2",
  "events:compute": "border-chart-5 text-chart-5",
  "events:models": "border-primary text-primary",
  "events:config": "border-status-info text-status-info",
  "events:storage": "border-status-warning text-status-warning",
  "events:system": "border-muted-foreground text-muted-foreground",
  "agents:results": "border-status-success text-status-success",
};
const streamStyle = (s: string) => STREAM_STYLES[s] ?? "border-border text-muted-foreground";

function streamLabel(s: string): string {
  return s.replace(/^events:/, "").replace(/^agents:/, "agents·");
}

export function Firehose() {
  const [events, setEvents] = useState<ParsedEvent[]>([]);
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [selectedStream, setSelectedStream] = useState<string>(ALL);
  const [subjectFilter, setSubjectFilter] = useState("");
  const [typeFilter, setTypeFilter] = useState("");
  const [paused, setPaused] = useState(false);
  const [streamError, setStreamError] = useState<string | null>(null);

  useEffect(() => {
    if (paused) return undefined;
    const stop = streamMetric(
      // Subscribe to the unified firehose; the streams rail filters client-side.
      "/event-hub/sse?streams=events:all",
      (frame) => {
        const item = parseFrame(frame);
        setStreamError(null);
        setEvents((prev) => [item, ...prev].slice(0, CAP));
        setCounts((prev) => ({ ...prev, [item.stream]: (prev[item.stream] ?? 0) + 1 }));
      },
      (msg) => setStreamError(msg),
    );
    return () => stop();
  }, [paused]);

  const totalCount = useMemo(
    () => Object.values(counts).reduce((sum, n) => sum + n, 0),
    [counts],
  );

  const filtered = useMemo(() => {
    return events.filter((e) => {
      if (selectedStream !== ALL && e.stream !== selectedStream) return false;
      if (subjectFilter && !(e.subject?.identifier ?? "").toLowerCase().includes(subjectFilter.toLowerCase())) return false;
      if (typeFilter && !e.event_type.toLowerCase().includes(typeFilter.toLowerCase())) return false;
      return true;
    });
  }, [events, selectedStream, subjectFilter, typeFilter]);

  return (
    <div className="grid grid-cols-1 lg:grid-cols-[220px_1fr] gap-4">
      {/* Streams rail */}
      <div className="rounded-lg border bg-card overflow-hidden">
        <div className="px-3 py-2 border-b text-xs font-medium text-muted-foreground">Streams</div>
        <ul className="divide-y max-h-[70vh] overflow-y-auto">
          {KNOWN_STREAMS.map((s) => (
            <li key={s}>
              <button
                onClick={() => setSelectedStream(s)}
                className={`w-full flex items-center gap-2 px-3 py-2 text-sm text-left hover:bg-secondary transition-colors ${
                  selectedStream === s ? "bg-secondary font-medium" : ""
                }`}
              >
                {s !== ALL && <span className={`h-2 w-2 rounded-full flex-shrink-0 ${streamStyle(s).split(" ")[0].replace("border-", "bg-")}`} />}
                <span className="truncate">{streamLabel(s)}</span>
                <span className="ml-auto tabular-nums text-xs text-muted-foreground">
                  {s === ALL ? totalCount : (counts[s] ?? 0)}
                </span>
              </button>
            </li>
          ))}
        </ul>
      </div>

      {/* Feed */}
      <div className="rounded-lg border bg-card overflow-hidden flex flex-col">
        <div className="flex flex-wrap items-center gap-2 px-3 py-2 border-b">
          <button
            onClick={() => setPaused((p) => !p)}
            className="inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs hover:bg-secondary"
          >
            {paused ? <Play className="h-3.5 w-3.5" /> : <Pause className="h-3.5 w-3.5" />}
            {paused ? "Resume" : "Pause"}
          </button>
          <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
            <Radio className={`h-3.5 w-3.5 ${paused ? "" : "text-status-success animate-pulse"}`} />
            {paused ? "paused" : "live"}
          </span>
          <div className="relative">
            <Search className="h-3.5 w-3.5 absolute left-2 top-1/2 -translate-y-1/2 text-muted-foreground" />
            <input
              value={subjectFilter}
              onChange={(e) => setSubjectFilter(e.target.value)}
              placeholder="filter subject…"
              className="rounded-md border bg-card pl-7 pr-2 py-1 text-xs w-44"
            />
          </div>
          <input
            value={typeFilter}
            onChange={(e) => setTypeFilter(e.target.value)}
            placeholder="filter event type…"
            className="rounded-md border bg-card px-2 py-1 text-xs w-44"
          />
          {(subjectFilter || typeFilter || selectedStream !== ALL) && (
            <button
              onClick={() => { setSubjectFilter(""); setTypeFilter(""); setSelectedStream(ALL); }}
              className="inline-flex items-center gap-1 rounded-md border px-2 py-1 text-xs hover:bg-secondary"
            >
              <X className="h-3 w-3" /> clear
            </button>
          )}
          <span className="ml-auto text-xs text-muted-foreground">
            {filtered.length} shown · {events.length} buffered
          </span>
        </div>

        {streamError && (
          <div className="px-3 py-1.5 text-xs text-status-error border-b bg-status-error/5">
            stream issue: {streamError} — reconnecting…
          </div>
        )}

        <div className="flex-1 overflow-y-auto max-h-[70vh]">
          {filtered.length === 0 ? (
            <EmptyState
              icon={<Radio />}
              title={events.length === 0 ? "Waiting for events…" : "No events match these filters"}
              description={events.length === 0
                ? "Live events published to the Event Hub will appear here as they happen."
                : "Try clearing the stream, subject, or event-type filters."}
            />
          ) : (
            <ul className="divide-y">
              {filtered.map((e) => {
                const isAgent = e.actor?.type === "agent";
                return (
                  <li
                    key={e.id}
                    className={`border-l-4 px-3 py-2 text-sm ${streamStyle(e.stream)}`}
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-medium text-foreground">{e.event_type}</span>
                      <span className={`text-[10px] uppercase rounded-full border px-1.5 py-0.5 ${streamStyle(e.stream)}`}>
                        {streamLabel(e.stream)}
                      </span>
                      {isAgent && (
                        <span className="inline-flex items-center gap-1 rounded-full bg-primary/10 text-primary px-1.5 py-0.5 text-[10px] font-medium">
                          <Bot className="h-3 w-3" /> agent
                        </span>
                      )}
                      <span className="ml-auto text-xs text-muted-foreground" title={e.timestamp ?? ""}>
                        {e.timestamp ? ageFrom(e.timestamp) || "just now" : "—"}
                      </span>
                    </div>
                    <div className="flex flex-wrap items-center gap-2 mt-0.5 text-xs text-muted-foreground">
                      {e.subject?.identifier && <span className="font-mono">{e.subject.identifier}</span>}
                      {e.actor?.name && <span>by {e.actor.name}</span>}
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}
