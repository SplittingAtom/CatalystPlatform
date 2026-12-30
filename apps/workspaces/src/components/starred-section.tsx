"use client";

import { useCallback, useState } from "react";
import { ExternalLink, FolderGit2, Play, Star } from "lucide-react";
import { Card, CardContent, CardFooter, StatusDot, useToast } from "@catalyst/ui";
import { usePolling } from "@/lib/use-polling";
import {
  getFavorites, unpauseWorkload, wlResume,
  type FavoriteProject, type Favorites, type FavoriteWorkload,
} from "@/lib/api";
import { toWorkload, WORKLOAD_STATE_STYLE, type Workload } from "@/lib/workload";
import { StarToggle } from "@/components/star-toggle";

/**
 * Starred Workloads and Projects on the Foundry home page (spec e9523fa8 D16).
 *
 * This strip is why the user opened the page — the cluster tiles below it are
 * ambient context — so it sits first and a starred Workload is launchable in
 * place, without navigating into its project.
 *
 * Renders from ONE `GET /favorites` call: the cards arrive hydrated.
 * Ordering is workloads first, then projects, each newest-starred first;
 * manual ordering is deliberately out of scope.
 */
export function StarredSection() {
  const [data, setData] = useState<Favorites | null>(null);
  const toast = useToast();

  const load = useCallback(() => {
    getFavorites().then(setData).catch(() => setData({ workloads: [], projects: [] }));
  }, []);
  usePolling(load, 30000);

  const workloads = data?.workloads ?? [];
  const projects = data?.projects ?? [];
  // Absent, not empty-stated, when nothing is starred: an empty section on the
  // landing page would cost a row and teach nothing.
  if (!data || (workloads.length === 0 && projects.length === 0)) return null;

  const act = async (fn: Promise<unknown>) => {
    try { await fn; load(); }
    catch (e) { toast.error((e as Error).message); }
  };

  return (
    <section>
      <h2 className="text-lg font-semibold tracking-tight mb-3 flex items-center gap-2">
        <Star className="h-4 w-4 text-status-warning fill-status-warning" /> Starred
      </h2>
      <div className="grid gap-3 grid-cols-1 min-[900px]:grid-cols-2 xl:grid-cols-3">
        {workloads.map((dto) => {
          const w = toWorkload(dto);
          return w && <StarredWorkloadCard key={dto.id} dto={dto} w={w} onAct={act} />;
        })}
        {projects.map((p) => (
          <StarredProjectCard key={p.ref} project={p} />
        ))}
      </div>
    </section>
  );
}

function StarredWorkloadCard({ dto, w, onAct }:
  { dto: FavoriteWorkload; w: Workload; onAct: (fn: Promise<unknown>) => void }) {
  const style = WORKLOAD_STATE_STYLE[w.state];
  const project = dto.project_ref ?? null;

  return (
    <Card className="relative overflow-hidden py-4 gap-3">
      <span aria-hidden
        className={`absolute left-0 top-0 bottom-0 w-[3px] ${style.rail} ${style.pulse ? "animate-pulse" : ""}`} />
      <CardContent className="flex-1 px-4 pl-5 space-y-1">
        <div className="flex items-center gap-2">
          <span className="flex items-center gap-1.5 text-xs shrink-0">
            <StatusDot status={style.tone} pulse={style.pulse} label={style.label} />
            <span className="text-muted-foreground">{style.label}</span>
          </span>
          <span className="font-medium truncate" title={w.name}>{w.name}</span>
          <span className="ml-auto shrink-0">
            <StarToggle type="workload" id={w.id} name={w.name} size="sm" />
          </span>
        </div>
        <div className="text-xs text-muted-foreground truncate">
          {w.container || "—"}
          {project && (
            <> · <a href={`/projects/${project}`} className="hover:underline">{project}</a></>
          )}
        </div>
      </CardContent>
      <CardFooter className="border-t px-4 pl-5 pt-3">
        <PrimaryAction workload={w} onAct={onAct} />
      </CardFooter>
    </Card>
  );
}

/** Same vocabulary as the Project page tile: Connect / Resume / Start. */
function PrimaryAction({ workload: w, onAct }:
  { workload: Workload; onAct: (fn: Promise<unknown>) => void }) {
  const cls = "inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground " +
    "px-3 py-1.5 text-sm font-medium hover:opacity-90 disabled:opacity-50";

  if (w.state === "running") {
    return (
      <button className={cls} onClick={() => window.open(`/runtimes/${w.id}/open`, "_blank")}>
        <ExternalLink className="h-4 w-4" /> Connect
      </button>
    );
  }
  if (w.state === "paused") {
    return (
      <button className={cls} disabled={!w.mine} title={w.mine ? undefined : "Provisioned by another member"}
        onClick={() => onAct(unpauseWorkload(w.id))}>
        <Play className="h-4 w-4" /> Resume
      </button>
    );
  }
  if (w.state === "provisioning" || w.state === "starting" || w.state === "stopping") {
    return <button className={cls} disabled><Play className="h-4 w-4" /> {WORKLOAD_STATE_STYLE[w.state].label}…</button>;
  }
  return (
    <button className={cls} disabled={!w.mine} title={w.mine ? undefined : "Provisioned by another member"}
      onClick={() => onAct(wlResume(w.id))}>
      <Play className="h-4 w-4" /> Start
    </button>
  );
}

function StarredProjectCard({ project: p }: { project: FavoriteProject }) {
  return (
    <Card className="py-3 gap-0">
      <CardContent className="px-4">
        <div className="flex items-center gap-2">
          <FolderGit2 className="h-4 w-4 text-primary shrink-0" />
          <a href={`/projects/${p.ref}`} className="font-medium truncate hover:underline" title={p.ref}>
            {p.project}
          </a>
          <span className="ml-auto shrink-0">
            <StarToggle type="project" id={p.ref} name={p.project} size="sm" />
          </span>
        </div>
        <div className="text-xs text-muted-foreground mt-1">
          {p.workspace} · {p.workload_count} workload{p.workload_count === 1 ? "" : "s"}
          {p.running_count > 0 && (
            <span className="ml-1 inline-flex items-center gap-1">
              <span className="inline-block h-2 w-2 rounded-full bg-status-success" />
              {p.running_count} running
            </span>
          )}
        </div>
        {p.last_commit && (
          <p className="text-xs text-muted-foreground mt-1 truncate" title={p.last_commit}>
            {p.last_commit}
          </p>
        )}
      </CardContent>
    </Card>
  );
}
