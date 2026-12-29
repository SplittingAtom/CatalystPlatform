"use client";

import { ArrowUpCircle, Layers } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle, StatusDot, Tooltip } from "@catalyst/ui";
import type { Deployment, ServingVersion } from "@/lib/api";
import { formatBytes, VALIDATION_BADGE } from "@/lib/serving";

/** Version registry table with per-row promote. */
export function VersionsSection({ versions, deployment, busy, onPromote }: {
  versions: ServingVersion[];
  deployment: Deployment | null;
  busy: boolean;
  onPromote: (version: number) => void;
}) {
  const active = deployment?.active_version ?? null;
  const sorted = [...versions].sort((a, b) => b.version - a.version);

  return (
    <Card>
      <CardHeader>
        <CardTitle as="h2" className="flex items-center gap-2">
          <Layers className="h-4 w-4 text-primary" /> Versions
        </CardTitle>
      </CardHeader>
      <CardContent>
        {sorted.length === 0 ? (
          <p className="text-sm text-muted-foreground">No versions registered yet.</p>
        ) : (
          <div className="overflow-x-auto rounded-md border">
            <table className="w-full text-xs">
              <thead>
                <tr className="border-b bg-background/60 text-left text-muted-foreground">
                  <th className="px-3 py-1.5 font-medium">Version</th>
                  <th className="px-3 py-1.5 font-medium">Flavor</th>
                  <th className="px-3 py-1.5 font-medium">Size</th>
                  <th className="px-3 py-1.5 font-medium">Source</th>
                  <th className="px-3 py-1.5 font-medium">Validation</th>
                  <th className="px-3 py-1.5 font-medium">Created</th>
                  <th className="px-3 py-1.5" />
                </tr>
              </thead>
              <tbody>
                {sorted.map((v) => {
                  const badge = VALIDATION_BADGE[v.validation_status] ?? VALIDATION_BADGE.pending;
                  const isActive = active === v.version;
                  const promotable = deployment != null && !isActive && v.validation_status === "valid";
                  const why = deployment == null ? "No deployment — deploy first"
                    : isActive ? "Already the active version"
                    : v.validation_status !== "valid" ? `Cannot promote a ${v.validation_status} version`
                    : `Promote to v${v.version}`;
                  return (
                    <tr key={v.id} className="border-b last:border-0">
                      <td className="px-3 py-1.5 font-mono">
                        v{v.version}
                        {isActive && (
                          <span className="ml-1.5 rounded-full border border-status-success/50 px-1.5 text-[10px] text-status-success">
                            active
                          </span>
                        )}
                      </td>
                      <td className="px-3 py-1.5">{v.flavor}</td>
                      <td className="px-3 py-1.5 text-muted-foreground">{formatBytes(v.artifact_size)}</td>
                      <td className="px-3 py-1.5 text-muted-foreground">{v.source}</td>
                      <td className="px-3 py-1.5">
                        <Tooltip label={v.validation_message || badge.label} align="left">
                          <span className="inline-flex items-center gap-1">
                            <StatusDot status={badge.tone}
                              pulse={v.validation_status === "validating"} /> {badge.label}
                          </span>
                        </Tooltip>
                      </td>
                      <td className="px-3 py-1.5 text-muted-foreground" title={v.created_at}>
                        {new Date(v.created_at).toLocaleString()}
                      </td>
                      <td className="px-3 py-1.5 text-right">
                        <Tooltip label={why} align="right">
                          <button onClick={() => onPromote(v.version)} disabled={!promotable || busy}
                            aria-label={`Promote to v${v.version}`}
                            className="inline-flex items-center gap-1 rounded border px-1.5 py-0.5 hover:bg-secondary disabled:opacity-40 disabled:cursor-not-allowed">
                            <ArrowUpCircle className="h-3 w-3" /> Promote
                          </button>
                        </Tooltip>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
