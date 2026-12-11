"use client";

/** Trace a correlation_id through the durable event log as an ordered
 * waterfall of hops, distinguishing agent-authored hops from user/system ones. */

import { useState } from "react";
import { Bot, Cog, GitBranch, Search, User } from "lucide-react";
import { Card, CardContent, EmptyState, useToast } from "@catalyst/ui";
import { getCascade, type CascadeResult } from "@/lib/reactions";

interface Hop {
  event_type: string;
  source: string;
  actor_type: string;
  actor_name: string;
  subject_identifier: string;
  event_timestamp: string;
}

/** The durable-log payload is columnar ({colName: [values...]}) — zip by
 * index into row objects, in schema order, so we don't assume column order. */
function toRows(result: CascadeResult["result"]): Hop[] {
  if (!result?.schema || !result.data) return [];
  const cols = result.schema.map((c) => c.name);
  const firstCol = cols[0];
  const len = result.row_count ?? (firstCol ? (result.data[firstCol]?.length ?? 0) : 0);
  const rows: Hop[] = [];
  for (let i = 0; i < len; i++) {
    const row: Record<string, unknown> = {};
    for (const c of cols) row[c] = result.data[c]?.[i];
    rows.push({
      event_type: String(row.event_type ?? "—"),
      source: String(row.source ?? "—"),
      actor_type: String(row.actor_type ?? ""),
      actor_name: String(row.actor_name ?? "—"),
      subject_identifier: String(row.subject_identifier ?? "—"),
      event_timestamp: String(row.event_timestamp ?? ""),
    });
  }
  return rows;
}

export function CascadeView() {
  const toast = useToast();
  const [correlationId, setCorrelationId] = useState("");
  const [result, setResult] = useState<CascadeResult | null>(null);
  const [loading, setLoading] = useState(false);

  const trace = async () => {
    const id = correlationId.trim();
    if (!id) { toast.error("Enter a correlation id"); return; }
    setLoading(true);
    try {
      const res = await getCascade(id);
      setResult(res);
    } catch (e) {
      toast.error((e as Error).message);
      setResult(null);
    } finally {
      setLoading(false);
    }
  };

  const rows = result ? toRows(result.result) : [];
  const unavailable = result?.result?.schema === undefined || result?.source === "unavailable";

  return (
    <div className="space-y-4">
      <Card>
        <CardContent className="flex flex-wrap items-end gap-2">
          <label className="block text-xs flex-1 min-w-[240px]">
            <span className="block text-muted-foreground mb-1">Correlation ID</span>
            <input
              value={correlationId}
              onChange={(e) => setCorrelationId(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter") trace(); }}
              placeholder="corr-123"
              className="w-full rounded-md border bg-background px-2 py-1.5 text-sm font-mono"
            />
          </label>
          <button
            onClick={trace}
            disabled={loading}
            className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90 disabled:opacity-50"
          >
            <Search className="h-3.5 w-3.5" /> {loading ? "Tracing…" : "Trace"}
          </button>
        </CardContent>
      </Card>

      {result === null ? (
        <EmptyState icon={<GitBranch />} title="No trace yet"
          description="Enter a correlation id — from a Firehose event or a dry-run match — to reconstruct its hop chain." />
      ) : unavailable || rows.length === 0 ? (
        <EmptyState icon={<GitBranch />} title="Cascade unavailable for this correlation id"
          description="The durable event log returned nothing for this id. Full cross-hop cascades (user action → agent → downstream result) require Phase-2 result events to be recorded." />
      ) : (
        <Card>
          <CardContent>
              <ol className="relative border-l border-border ml-2 space-y-4">
                {rows.map((hop, i) => {
                  const isAgent = hop.actor_type === "agent";
                  const isSystem = hop.actor_type === "system";
                  const Icon = isAgent ? Bot : isSystem ? Cog : User;
                  return (
                    <li key={i} className="ml-4">
                      <span
                        className={`absolute -left-[9px] mt-0.5 flex h-4 w-4 items-center justify-center rounded-full border ${
                          isAgent ? "bg-primary/10 border-primary text-primary" : "bg-card border-border text-muted-foreground"
                        }`}
                      >
                        <Icon className="h-2.5 w-2.5" />
                      </span>
                      <div className="flex flex-wrap items-center gap-2 text-sm">
                        <span className="font-medium">{hop.event_type}</span>
                        <span className={`text-xs rounded-full border px-1.5 py-0.5 ${
                          isAgent ? "border-primary/40 text-primary" : "border-border text-muted-foreground"
                        }`}>
                          {hop.actor_type || "unknown"}
                        </span>
                        <span className="text-xs text-muted-foreground">{hop.actor_name}</span>
                        <span className="ml-auto text-xs text-muted-foreground">{hop.event_timestamp}</span>
                      </div>
                      <div className="text-xs text-muted-foreground font-mono mt-0.5">
                        {hop.source} · {hop.subject_identifier}
                      </div>
                    </li>
                  );
                })}
              </ol>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
