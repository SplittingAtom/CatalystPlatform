"use client";

import { useCallback, useEffect, useState } from "react";
import { Archive, ArchiveRestore, CheckCircle2, Hammer, Star } from "lucide-react";
import { StatusDot } from "@catalyst/ui";
import {
  activateContainerVersion, deprecateContainerVersion, getContainerVersions,
  rebuildContainerVersion, restoreContainerVersion,
  type ContainerVersion, type RuntimeImage,
} from "@/lib/api";

const fmtWhen = (iso?: string | null) =>
  iso ? new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "—";

/** Versions tab: list every build, activate / rebuild / deprecate / restore. */
export function ContainerVersionsTab({ rt, building, onError, onRuntimeUpdated, onBuildStarted }: {
  rt: RuntimeImage;
  building: boolean;
  onError: (e: string | null) => void;
  onRuntimeUpdated: (r: RuntimeImage) => void;
  onBuildStarted: () => void;
}) {
  const [versions, setVersions] = useState<ContainerVersion[] | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const load = useCallback(() => {
    getContainerVersions(rt.id).then(setVersions)
      .catch((e) => onError((e as Error).message));
  }, [rt.id, onError]);
  useEffect(load, [load]);

  const act = async (id: string, fn: () => Promise<unknown>, after?: (r: unknown) => void) => {
    setBusyId(id); onError(null);
    try {
      const result = await fn();
      after?.(result);
      load();
    } catch (e) { onError((e as Error).message); }
    setBusyId(null);
  };

  if (versions === null) {
    return <p className="text-sm text-muted-foreground">Loading versions…</p>;
  }
  if (versions.length === 0) {
    return <p className="text-sm text-muted-foreground">No versions yet — build one from the Dockerfile tab.</p>;
  }

  return (
    <table className="w-full text-sm">
      <thead>
        <tr className="text-left text-xs text-muted-foreground border-b">
          <th className="py-1.5 pr-2 font-medium">Version</th>
          <th className="py-1.5 pr-2 font-medium">Status</th>
          <th className="py-1.5 pr-2 font-medium">Built</th>
          <th className="py-1.5 pr-2 font-medium">Note</th>
          <th className="py-1.5 font-medium text-right">Actions</th>
        </tr>
      </thead>
      <tbody className="divide-y">
        {versions.map((v) => {
          const deprecated = v.deprecated_at != null;
          const busy = busyId === v.id;
          return (
            <tr key={v.id} className={deprecated ? "opacity-50" : undefined}>
              <td className="py-2 pr-2">
                <span className="inline-flex items-center gap-1.5 font-mono">
                  {v.is_active && <Star className="h-3.5 w-3.5 text-primary fill-primary" aria-label="Active version" />}
                  v{v.version_number ?? "?"}
                </span>
                {deprecated && (
                  <span className="ml-2 text-[10px] uppercase tracking-wide rounded-full border border-status-warning/50 text-status-warning px-1.5 py-0.5">
                    deprecated
                  </span>
                )}
              </td>
              <td className="py-2 pr-2">
                <span className="inline-flex items-center gap-1.5">
                  <StatusDot status={v.status === "complete" ? "success" : v.status === "failed" ? "error" : "warning"} />
                  {v.status}
                </span>
              </td>
              <td className="py-2 pr-2 text-xs text-muted-foreground">{fmtWhen(v.finished_at ?? v.started_at)}</td>
              <td className="py-2 pr-2 text-xs text-muted-foreground max-w-[14rem] truncate" title={v.note ?? undefined}>
                {v.note ?? "—"}
              </td>
              <td className="py-2 text-right whitespace-nowrap">
                {!v.is_active && (
                  <button
                    onClick={() => act(v.id, () => activateContainerVersion(rt.id, v.id),
                      (r) => onRuntimeUpdated(r as RuntimeImage))}
                    disabled={busy || deprecated || v.status !== "complete"}
                    title={deprecated ? "Deprecated versions cannot be activated"
                      : v.status !== "complete" ? "Only complete builds can be activated" : "Make this the active version"}
                    className="inline-flex items-center gap-1 rounded-md border px-2 py-1 text-xs hover:bg-secondary disabled:opacity-40 mr-1.5">
                    <CheckCircle2 className="h-3.5 w-3.5" /> Activate
                  </button>
                )}
                <button
                  onClick={() => act(v.id, () => rebuildContainerVersion(rt.id, v.id), () => onBuildStarted())}
                  disabled={busy || building}
                  title={building ? "A build is already running for this container" : "Build a new version from this version's Dockerfile"}
                  className="inline-flex items-center gap-1 rounded-md border px-2 py-1 text-xs hover:bg-secondary disabled:opacity-40 mr-1.5">
                  <Hammer className="h-3.5 w-3.5" /> Rebuild
                </button>
                {deprecated ? (
                  <button
                    onClick={() => act(v.id, () => restoreContainerVersion(rt.id, v.id))}
                    disabled={busy}
                    title="Lift deprecation so this version can be activated again"
                    className="inline-flex items-center gap-1 rounded-md border px-2 py-1 text-xs hover:bg-secondary disabled:opacity-40">
                    <ArchiveRestore className="h-3.5 w-3.5" /> Restore
                  </button>
                ) : (
                  <button
                    onClick={() => act(v.id, () => deprecateContainerVersion(rt.id, v.id))}
                    disabled={busy || v.is_active}
                    title={v.is_active ? "The active version cannot be deprecated — activate another version first"
                      : "Block this version from activation and new instances"}
                    className="inline-flex items-center gap-1 rounded-md border px-2 py-1 text-xs hover:bg-secondary disabled:opacity-40">
                    <Archive className="h-3.5 w-3.5" /> Deprecate
                  </button>
                )}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
