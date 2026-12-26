"use client";

/**
 * App launcher — every deployed Foundry Application as a tile.
 *
 * Served at apps.foundry.<domain> (and at /apps inside the portal). One BFF
 * call returns the grid, favicons already inlined, so tiles paint at once.
 */

import { useEffect, useMemo, useState } from "react";
import { Card, CardContent } from "@catalyst/ui";
import { AppNav } from "@/components/app-nav";
import { listApps, type LauncherApp } from "@/lib/api";
import { SessionError } from "@/lib/session";
import { usePolling } from "@/lib/use-polling";

/** Deterministic tile colour so an app keeps the same badge across loads. */
const MONOGRAM_COLORS = [
  "#2563eb", "#7c3aed", "#0891b2", "#059669",
  "#d97706", "#dc2626", "#db2777", "#4f46e5",
];

function monogram(name: string): { initials: string; color: string } {
  const words = name.trim().split(/[\s/_-]+/).filter(Boolean);
  const initials = (words.length >= 2
    ? words[0][0] + words[1][0]
    : (words[0] ?? "?").slice(0, 2)).toUpperCase();
  let hash = 0;
  for (const ch of name) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0;
  return { initials, color: MONOGRAM_COLORS[hash % MONOGRAM_COLORS.length] };
}

const STATUS_LABEL: Record<string, string> = {
  ready: "", provisioning: "Starting…", pending: "Starting…",
  starting: "Starting…", stopping: "Stopping…", stopped: "Hibernated",
  paused: "Paused", error: "Error", terminating: "Deleting…",
};

function AppTile({ app }: { app: LauncherApp }) {
  const live = app.status === "ready" && !!app.url;
  const { initials, color } = monogram(app.name);
  const note = STATUS_LABEL[app.status ?? ""] ?? app.status ?? "";

  const inner = (
    <>
      <div className="flex h-14 w-14 items-center justify-center overflow-hidden rounded-xl border bg-background">
        {app.icon ? (
          // eslint-disable-next-line @next/next/no-img-element -- data URI from the BFF
          <img src={app.icon} alt="" className="h-9 w-9 object-contain" />
        ) : (
          <span className="text-lg font-semibold text-white/95 flex h-full w-full items-center justify-center"
                style={{ backgroundColor: color }}>{initials}</span>
        )}
      </div>
      <div className="mt-3 w-full text-center">
        <div className="truncate text-sm font-medium capitalize">{app.name}</div>
        {app.project && (
          <div className="truncate text-xs text-muted-foreground">{app.project}</div>
        )}
        {note && (
          <div className={`mt-1 text-[11px] ${app.status === "error"
            ? "text-red-400" : "text-muted-foreground"}`}>{note}</div>
        )}
      </div>
    </>
  );

  const shell = "h-full items-center py-4 gap-3 transition";

  return live ? (
    <a href={app.url!} target="_blank" rel="noopener noreferrer"
       title={`Open ${app.name} — ${app.url}`}
       className="block">
      <Card className={shell}>
        <CardContent className="flex flex-col items-center px-4">{inner}</CardContent>
      </Card>
    </a>
  ) : (
    <div title={app.status_message || note || app.status || ""}
         className="cursor-not-allowed opacity-55">
      <Card className={`${shell} hover:border-border hover:shadow-none`}>
        <CardContent className="flex flex-col items-center px-4">{inner}</CardContent>
      </Card>
    </div>
  );
}

export default function AppsLauncherPage() {
  const [apps, setApps] = useState<LauncherApp[]>([]);
  const [query, setQuery] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useMemo(() => async () => {
    try {
      const data = await listApps();
      setApps(data.apps);
      setError(null);
    } catch (e) {
      if (e instanceof SessionError) setError("Your session expired — sign in again.");
      else setError((e as Error).message || "Could not load applications.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);
  // Apps come and go; a slow refresh keeps the wall current without churn.
  usePolling(load, 30000, true);

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return apps;
    return apps.filter((a) =>
      a.name.toLowerCase().includes(q) ||
      a.project.toLowerCase().includes(q) ||
      (a.subdomain ?? "").toLowerCase().includes(q));
  }, [apps, query]);

  return (
    <AppNav>
      <div className="mx-auto max-w-6xl px-6 py-8">
        <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 className="text-2xl font-semibold">Applications</h1>
            <p className="text-sm text-muted-foreground">
              Everything deployed in Foundry that you can reach.
            </p>
          </div>
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search applications…"
            aria-label="Search applications"
            className="w-64 rounded-md border bg-background px-3 py-2 text-sm"
          />
        </div>

        {error && (
          <div className="rounded-md border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-300">
            {error}
          </div>
        )}

        {!error && loading && (
          <p className="text-sm text-muted-foreground">Loading applications…</p>
        )}

        {!error && !loading && shown.length === 0 && (
          <Card className="max-w-md mx-auto text-center">
            <CardContent>
              <p className="text-sm font-medium">
                {apps.length === 0 ? "No applications deployed yet" : "No matches"}
              </p>
              <p className="mt-1 text-sm text-muted-foreground">
                {apps.length === 0
                  ? "Deploy one from a Project's Workloads section and it will appear here."
                  : "Try a different search."}
              </p>
            </CardContent>
          </Card>
        )}

        {shown.length > 0 && (
          <div className="grid grid-cols-[repeat(auto-fill,minmax(150px,1fr))] gap-4">
            {shown.map((app) => <AppTile key={app.id} app={app} />)}
          </div>
        )}
      </div>
    </AppNav>
  );
}
