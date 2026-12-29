"use client";

import { use, useCallback, useEffect, useMemo, useState } from "react";
import {
  ArrowLeft, BrainCircuit, ChevronRight, ExternalLink, FolderGit2,
  Rocket, Sparkles, Table2,
} from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle, useToast } from "@catalyst/ui";
import { AppNav } from "@/components/app-nav";
import { RailSection } from "@/components/left-rail";
import { StarToggle } from "@/components/star-toggle";
import {
  getContainers, getFile, getServedModels, getTree, getWorkloads,
  provisionWorkload, type Container, type ServedModel,
} from "@/lib/api";
import { usePolling } from "@/lib/use-polling";
import {
  appUrl, isRunning, toWorkloads, WORKLOAD_STATE_STYLE, type Workload,
} from "@/lib/workload";

const AUTOML_CONTAINER_SLUG = "automl-studio";
const POLL_MS = 4000;

const slugify = (s: string) =>
  s.toLowerCase().replace(/[^a-z0-9-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40);

/** models/<slug>/metrics.json committed by the studio's "Save to project". */
interface SavedModel {
  slug: string;
  label: string | null;
  target_column: string;
  task: string;
  metrics: Record<string, number> | null;
  created_at: string | null;
}

export default function AutomlPage({ params }:
  { params: Promise<{ owner: string; repo: string }> }) {
  const { owner, repo } = use(params);
  const toast = useToast();
  const [error, setError] = useState<string | null>(null);
  const [container, setContainer] = useState<Container | null>(null);
  const [containersLoaded, setContainersLoaded] = useState(false);
  const [studio, setStudio] = useState<Workload | null>(null);
  const [workloadsLoaded, setWorkloadsLoaded] = useState(false);
  const [launching, setLaunching] = useState(false);
  const [saved, setSaved] = useState<SavedModel[]>([]);
  const [served, setServed] = useState<ServedModel[]>([]);

  useEffect(() => {
    getContainers()
      .then((all) => setContainer(all.find((c) => c.slug === AUTOML_CONTAINER_SLUG) ?? null))
      .catch((e) => setError((e as Error).message))
      .finally(() => setContainersLoaded(true));
  }, []);

  const refreshStudio = useCallback(() => {
    getWorkloads(owner, repo)
      .then((rows) => {
        const workloads = toWorkloads(rows);
        setStudio(
          workloads.find(
            (w) =>
              w.type === "application" &&
              (w.container === AUTOML_CONTAINER_SLUG ||
                (container !== null && w.containerId === container.id)),
          ) ?? null,
        );
      })
      .catch((e) => setError((e as Error).message))
      .finally(() => setWorkloadsLoaded(true));
  }, [owner, repo, container]);

  // Poll faster only while the studio is coming up.
  usePolling(refreshStudio, studio && !isRunning(studio) ? POLL_MS : POLL_MS * 5);

  // The first poll can fire before the container list resolves (matching by
  // slug only) — re-check as soon as the container id is known.
  useEffect(() => {
    if (container) refreshStudio();
  }, [container, refreshStudio]);

  const refreshModels = useCallback(() => {
    getTree(owner, repo)
      .then(async ({ tree }) => {
        const metricFiles = tree
          .filter((e) => /^models\/[^/]+\/metrics\.json$/.test(e.path))
          .slice(0, 24);
        const models = await Promise.all(
          metricFiles.map(async (entry) => {
            const slug = entry.path.split("/")[1];
            try {
              const file = await getFile(owner, repo, entry.path);
              const parsed = JSON.parse(file.content);
              return {
                slug,
                label: parsed.label ?? null,
                target_column: parsed.target_column ?? "?",
                task: parsed.task ?? "model",
                metrics: parsed.metrics ?? null,
                created_at: parsed.created_at ?? null,
              } satisfies SavedModel;
            } catch {
              return null;
            }
          }),
        );
        setSaved(models.filter((m): m is SavedModel => m !== null));
      })
      .catch(() => setSaved([])); // empty repo → no saved models, not an error
    getServedModels(owner, repo)
      .then((r) => setServed(r.models))
      .catch(() => setServed([]));
  }, [owner, repo]);

  usePolling(refreshModels, POLL_MS * 5);

  const launch = async () => {
    if (!container) return;
    setLaunching(true);
    try {
      await provisionWorkload(owner, repo, {
        container_id: container.id,
        type: "application",
        label: "automl-studio",
        subdomain: slugify(`${repo}-automl`),
        access_tier: "workspace",
        storage_gb: 10,
        cpus: 2,
        memory_mb: 4096,
      });
      toast.success("AutoML Studio is provisioning");
      refreshStudio();
    } catch (e) {
      const m = (e as Error).message;
      setError(m);
      toast.error(m);
    } finally {
      setLaunching(false);
    }
  };

  const sidebar = (
    <>
      <a href={`/projects/${owner}/${repo}`}
        className="inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeft className="h-4 w-4" /> {repo}
      </a>
      <RailSection title="Project" icon={<FolderGit2 />}>
        <Card className="py-4 gap-0">
          <CardContent className="px-4 space-y-2">
            <div className="flex items-center gap-1.5">
              <span className="font-medium truncate" title={repo}>{repo}</span>
              <StarToggle type="project" id={`${owner}/${repo}`} name={repo} size="sm" />
            </div>
            <div className="text-xs text-muted-foreground truncate">{owner}/{repo}</div>
          </CardContent>
        </Card>
      </RailSection>
      <RailSection title="How it works" icon={<Sparkles />}>
        <Card className="py-4 gap-0">
          <CardContent className="px-4">
            <ol className="space-y-1.5 text-xs text-muted-foreground list-decimal list-inside">
              <li>Launch the studio — it runs as a Workload in this project</li>
              <li>Drop in a CSV (saved to the repo) or import a Feature Store dataset</li>
              <li>Training runs inside the studio container</li>
              <li>Artifacts are committed to <code>/models</code> in the repo</li>
              <li>Deploy the model as a live endpoint from the results page</li>
            </ol>
          </CardContent>
        </Card>
      </RailSection>
    </>
  );

  return (
    <AppNav sidebar={sidebar}>
      <nav className="flex items-center gap-1 text-sm text-muted-foreground">
        <a href="/" className="hover:text-foreground hover:underline">Workspaces</a>
        <ChevronRight className="h-3.5 w-3.5" />
        <a href={`/workspaces/${owner}`} className="hover:text-foreground hover:underline">{owner}</a>
        <ChevronRight className="h-3.5 w-3.5" />
        <a href={`/projects/${owner}/${repo}`} className="hover:text-foreground hover:underline">{repo}</a>
        <ChevronRight className="h-3.5 w-3.5" />
        <span className="text-foreground font-medium">AutoML</span>
      </nav>
      <h1 className="text-2xl font-semibold tracking-tight flex items-center gap-2">
        <BrainCircuit className="h-6 w-6 text-primary" /> AutoML
      </h1>

      {error && (
        <div className="rounded-md border border-status-error/40 bg-status-error/5 px-4 py-2 text-sm text-status-error">
          {error}
        </div>
      )}

      <StudioCard
        container={container}
        containersLoaded={containersLoaded}
        workloadsLoaded={workloadsLoaded}
        studio={studio}
        launching={launching}
        onLaunch={launch}
      />
      <SavedModelsSection owner={owner} repo={repo} saved={saved} served={served} />
    </AppNav>
  );
}

function StudioCard({ container, containersLoaded, workloadsLoaded, studio, launching, onLaunch }: {
  container: Container | null;
  containersLoaded: boolean;
  workloadsLoaded: boolean;
  studio: Workload | null;
  launching: boolean;
  onLaunch: () => void;
}) {
  const url = studio ? appUrl(studio) : null;
  const style = studio ? WORKLOAD_STATE_STYLE[studio.state] : null;
  return (
    <Card>
      <CardHeader>
        <CardTitle as="h2" className="flex items-center gap-2">
          <Sparkles className="h-4 w-4 text-primary" /> AutoML Studio
        </CardTitle>
        <CardDescription>
          Build a prediction model from a spreadsheet or a Feature Store dataset —
          no machine learning experience needed. The studio runs as an Application
          Workload in this project; models train inside its container and land in
          the project repo.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {!containersLoaded || !workloadsLoaded ? (
          <p className="text-sm text-muted-foreground">Loading…</p>
        ) : !container ? (
          <p className="text-sm text-status-warning">
            The AutoML Studio container isn&apos;t registered on this cluster yet —
            ask an administrator to run the automl-studio seed.
          </p>
        ) : studio ? (
          <div className="flex items-center gap-3 flex-wrap">
            {style && (
              <span className="inline-flex items-center gap-1.5 text-sm">
                <span className={`h-2 w-2 rounded-full ${style.rail} ${style.pulse ? "animate-pulse" : ""}`} />
                {style.label}
              </span>
            )}
            {url && isRunning(studio) ? (
              <a href={url} target="_blank" rel="noreferrer"
                className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90">
                Open Studio <ExternalLink className="h-3.5 w-3.5" />
              </a>
            ) : (
              <span className="text-sm text-muted-foreground">
                {studio.statusMessage ?? "The studio is getting ready — this can take a minute on first launch."}
              </span>
            )}
          </div>
        ) : (
          <button onClick={onLaunch} disabled={launching}
            className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90 disabled:opacity-50">
            <Rocket className="h-4 w-4" /> {launching ? "Launching…" : "Launch AutoML Studio"}
          </button>
        )}
      </CardContent>
    </Card>
  );
}

function SavedModelsSection({ owner, repo, saved, served }: {
  owner: string; repo: string; saved: SavedModel[]; served: ServedModel[];
}) {
  const servedBySuffix = useMemo(() => new Map(served.map((m) => [m.slug, m])), [served]);
  return (
    <Card>
      <CardHeader>
        <CardTitle as="h2" className="flex items-center gap-2">
          <Table2 className="h-4 w-4 text-primary" /> Saved models
        </CardTitle>
      </CardHeader>
      <CardContent>
        {saved.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            Nothing saved yet — models you save from the studio land in this
            project&apos;s repo under <code>/models</code> and show up here.
          </p>
        ) : (
          <div className="grid gap-3 grid-cols-1 min-[900px]:grid-cols-2 xl:grid-cols-3">
            {saved.map((m) => {
              const deployed = servedBySuffix.get(m.slug) ??
                served.find((s) => m.slug.startsWith(s.slug) || s.slug.startsWith(m.slug));
              return (
                <div key={m.slug} className="rounded-lg border bg-background p-3 space-y-1.5">
                  <div className="font-medium truncate" title={m.slug}>
                    {m.label ?? m.slug}
                  </div>
                  <div className="text-xs text-muted-foreground">
                    Predicts <span className="text-foreground">{m.target_column}</span> · {m.task}
                  </div>
                  <div className="text-xs text-muted-foreground">
                    {headlineMetric(m)}
                  </div>
                  <div className="flex items-center gap-2 pt-1">
                    <a href={`/projects/${owner}/${repo}?path=models/${m.slug}`}
                      className="text-xs text-primary hover:underline">
                      models/{m.slug}
                    </a>
                    {deployed && (
                      <a href={`/projects/${owner}/${repo}/models/${deployed.slug}`}
                        className="inline-flex items-center gap-1 text-xs text-status-success hover:underline">
                        <Rocket className="h-3 w-3" /> deployed
                      </a>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function headlineMetric(m: SavedModel): string {
  if (!m.metrics) return "no metrics recorded";
  if (m.task === "classification" && typeof m.metrics.accuracy === "number") {
    return `${(m.metrics.accuracy * 100).toFixed(1)}% accuracy on held-out rows`;
  }
  if (typeof m.metrics.r2 === "number") {
    return `R² ${m.metrics.r2.toFixed(3)} on held-out rows`;
  }
  return "no metrics recorded";
}
