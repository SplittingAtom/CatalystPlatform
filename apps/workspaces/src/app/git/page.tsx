"use client";

import { useCallback, useEffect, useState } from "react";
import { ChevronRight, Database, FolderGit2, GitBranch, HardDrive, Lock, RefreshCw, Server } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle, Tile, useToast } from "@catalyst/ui";
import { SettingsShell } from "@/components/settings-nav";
import { SettingsBackLink } from "@/components/settings-back-link";
import { getGitOverview, type GitOverview, type GitWorkspace } from "@/lib/api";
import { ageFrom } from "@/lib/age";

/** "active 3d ago" / "active just now" / "no activity". */
function activityLabel(updatedAt?: string | null): string {
  const age = ageFrom(updatedAt);
  if (!age) return "no activity";
  return age === "just now" ? "active just now" : `active ${age} ago`;
}

/** Forgejo reports repo size in KiB. */
function fmtSize(kb: number): string {
  if (kb >= 1024 * 1024) return `${(kb / 1024 / 1024).toFixed(1)} GiB`;
  if (kb >= 1024) return `${(kb / 1024).toFixed(1)} MiB`;
  return `${kb} KiB`;
}

export default function GitSettingsPage() {
  const [data, setData] = useState<GitOverview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState<Set<string>>(new Set());
  const toast = useToast();

  const load = useCallback(() => {
    getGitOverview().then((d) => { setData(d); setError(null); })
      .catch((e) => { setError((e as Error).message); toast.error((e as Error).message); });
  }, [toast]);
  useEffect(load, [load]);

  const toggle = (name: string) => {
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(name)) next.delete(name); else next.add(name);
      return next;
    });
  };

  return (
    <SettingsShell active="git">
      <SettingsBackLink />
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold flex items-center gap-2">
          <FolderGit2 className="h-6 w-6 text-primary" /> Git
        </h1>
        <button onClick={load} className="p-1.5 rounded hover:bg-secondary" title="Refresh">
          <RefreshCw className="h-4 w-4" />
        </button>
      </div>
      <p className="text-sm text-muted-foreground">
        The Forgejo forge behind every Workspace and Project — repository
        activity and disk usage, platform-wide.
      </p>

      {error && <p className="text-sm text-status-error">{error}</p>}

      {/* Forge rollup tiles */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <Tile title="Forgejo" icon={<Server />}
          value={data?.forgejo.version ? `v${data.forgejo.version}` : "—"}
          footer={data ? data.forgejo.url.replace(/^https?:\/\//, "") : "loading…"} />
        <Tile title="Workspaces" icon={<FolderGit2 />}
          value={data ? `${data.forgejo.org_count}` : "—"} footer="Forgejo organizations" />
        <Tile title="Projects" icon={<GitBranch />}
          value={data ? `${data.forgejo.repo_count}` : "—"} footer="repositories" />
        <Tile title="Disk usage" icon={<HardDrive />}
          value={data ? fmtSize(data.forgejo.total_size_kb) : "—"} footer="all repositories" />
      </div>

      {/* Workspaces with their projects */}
      <Card>
        <CardHeader>
          <CardTitle as="h2" className="flex items-center gap-2">
            <Database className="h-4 w-4 text-primary" /> Workspaces
          </CardTitle>
        </CardHeader>
        <CardContent>
          {data === null ? (
            <p className="text-sm text-muted-foreground">{error ? "Unavailable." : "Loading…"}</p>
          ) : data.workspaces.length === 0 ? (
            <p className="text-sm text-muted-foreground">No Workspaces on the forge.</p>
          ) : (
            <ul className="divide-y">
              {data.workspaces.map((w) => (
                <WorkspaceRow key={w.name} ws={w} open={open.has(w.name)} onToggle={() => toggle(w.name)} />
              ))}
            </ul>
          )}
        </CardContent>
      </Card>
    </SettingsShell>
  );
}

function WorkspaceRow({ ws, open, onToggle }:
  { ws: GitWorkspace; open: boolean; onToggle: () => void }) {
  return (
    <li>
      <button onClick={onToggle} className="flex items-center gap-2 py-2 w-full text-left text-sm hover:text-primary">
        <ChevronRight className={`h-4 w-4 transition-transform ${open ? "rotate-90" : ""}`} />
        <FolderGit2 className="h-4 w-4 text-muted-foreground" />
        <span className="font-medium">{ws.name}</span>
        {ws.description && <span className="text-xs text-muted-foreground truncate max-w-xs">{ws.description}</span>}
        <span className="ml-auto text-xs text-muted-foreground">
          {ws.repo_count} project{ws.repo_count === 1 ? "" : "s"} · {fmtSize(ws.total_size_kb)}
        </span>
      </button>
      {open && (
        <ul className="ml-6 mb-2 rounded-md border bg-background/40 divide-y">
          {ws.projects.length === 0 && (
            <li className="px-3 py-2 text-xs text-muted-foreground">No projects in this Workspace.</li>
          )}
          {ws.projects.map((p) => (
            <li key={p.name} className="flex items-center gap-2 px-3 py-1.5 text-sm">
              <GitBranch className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
              <a href={`/projects/${encodeURIComponent(ws.name)}/${encodeURIComponent(p.name)}`}
                className="font-mono hover:text-primary hover:underline">{p.name}</a>
              {p.private && (
                <span className="inline-flex items-center gap-1 text-[10px] uppercase tracking-wide rounded-full border px-1.5 py-0.5 text-muted-foreground">
                  <Lock className="h-3 w-3" /> private
                </span>
              )}
              {p.empty && (
                <span className="text-[10px] uppercase tracking-wide rounded-full border px-1.5 py-0.5 text-muted-foreground">empty</span>
              )}
              <span className="ml-auto flex items-center gap-3 text-xs text-muted-foreground">
                <span title={p.updated_at ? `Last activity ${new Date(p.updated_at).toLocaleString()}` : "No recorded activity"}>
                  {activityLabel(p.updated_at)}
                </span>
                <span className="inline-flex items-center gap-1" title="Repository disk usage">
                  <HardDrive className="h-3 w-3" /> {fmtSize(p.size_kb)}
                </span>
              </span>
            </li>
          ))}
        </ul>
      )}
    </li>
  );
}
