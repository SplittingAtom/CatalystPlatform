"use client";

import { use, useCallback, useMemo, useState } from "react";
import {
  ArrowUpCircle, ChevronRight, Globe, History, KeyRound, Rocket, RotateCcw, Trash2,
} from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle, StatusDot, useConfirm, useToast } from "@catalyst/ui";
import { AppNav } from "@/components/app-nav";
import {
  createDeployment, deleteDeployment, getDeploymentHistory, getServedModel,
  promoteDeployment, rollbackDeployment,
  type DeployHistoryEntry, type ResourceProfile, type ServedModelDetail,
  type ServingAuthMode,
} from "@/lib/api";
import { SessionError } from "@/lib/session";
import {
  activeSignatureVersion, DEPLOYMENT_STATUS_STYLE, isTransitioning,
  RESOURCE_PROFILES, servingClusterBase, servingExternalBase,
} from "@/lib/serving";
import { usePolling } from "@/lib/use-polling";
import { CopyButton } from "@/components/serving/copy-button";
import { TestConsole } from "@/components/serving/test-console";
import { ModelMetrics } from "@/components/serving/model-metrics";
import { SampleCode } from "@/components/serving/sample-code";
import { ApiDocs } from "@/components/serving/api-docs";
import { KeysSection } from "@/components/serving/keys-section";
import { VersionsSection } from "@/components/serving/versions-section";

const HISTORY_DOT: Record<DeployHistoryEntry["status"], "success" | "warning" | "error" | "neutral"> = {
  started: "warning", succeeded: "success", failed: "error", aborted: "neutral",
};

/**
 * A Deployed Model's page: overview + controls, keyless test console,
 * generated sample code, signature-rendered API docs, keys, versions
 * (spec: Model Serving frontend, Deliverable 3).
 */
export default function ModelPage({ params }:
  { params: Promise<{ owner: string; repo: string; slug: string }> }) {
  const { owner, repo, slug } = use(params);
  const toast = useToast();
  const confirm = useConfirm();

  const [detail, setDetail] = useState<ServedModelDetail | null>(null);
  const [history, setHistory] = useState<DeployHistoryEntry[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    getServedModel(owner, repo, slug)
      .then((d) => { setDetail(d); setError(null); })
      .catch((e) => setError(
        e instanceof SessionError ? "Your Catalyst session expired — sign in again." : (e as Error).message));
    getDeploymentHistory(owner, repo, slug)
      .then((r) => setHistory(r.history))
      .catch(() => { /* history is best-effort (404 until first deployment) */ });
  }, [owner, repo, slug]);

  // 5s while deploying/promoting, else 15s.
  const transitioning = isTransitioning(detail?.deployment);
  usePolling(load, transitioning ? 5000 : 15000);

  const deployment = detail?.deployment ?? null;
  const versions = useMemo(() => detail?.versions ?? [], [detail]);
  const sigVersion = useMemo(
    () => activeSignatureVersion(versions, deployment), [versions, deployment]);
  const activeVersion = deployment?.active_version != null
    ? versions.find((v) => v.version === deployment.active_version) ?? null
    : null;

  const act = async (successMsg: string, fn: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await fn();
      toast.success(successMsg);
      load();
    } catch (e) {
      const m = (e as Error).message;
      setError(m); toast.error(m);
    } finally {
      setBusy(false);
    }
  };

  const promote = (version: number) =>
    act(`Promoting to v${version}…`, () => promoteDeployment(owner, repo, slug, version));
  const rollback = () =>
    act("Rolling back to the previous version…", () => rollbackDeployment(owner, repo, slug));
  const removeDeployment = async () => {
    if (!(await confirm({
      title: `Delete the deployment of "${detail?.name ?? slug}"?`,
      description: "The endpoint stops serving immediately. Registered versions are kept.",
      confirmLabel: "Delete deployment",
      destructive: true,
    }))) return;
    void act("Deployment deletion started", () => deleteDeployment(owner, repo, slug));
  };

  return (
    <AppNav>
      <div className="space-y-6">
        <nav className="flex items-center gap-1 text-sm text-muted-foreground">
          <a href="/" className="hover:text-foreground hover:underline">Workspaces</a>
          <ChevronRight className="h-3.5 w-3.5" />
          <a href={`/workspaces/${owner}`} className="hover:text-foreground hover:underline">{owner}</a>
          <ChevronRight className="h-3.5 w-3.5" />
          <a href={`/projects/${owner}/${repo}`} className="hover:text-foreground hover:underline">{repo}</a>
          <ChevronRight className="h-3.5 w-3.5" />
          <span className="text-foreground font-medium">{detail?.name ?? slug}</span>
        </nav>

        <div className="flex items-center gap-2">
          <h1 className="text-2xl font-semibold tracking-tight flex items-center gap-2">
            <Rocket className="h-6 w-6 text-primary" /> {detail?.name ?? slug}
          </h1>
          {deployment && (deployment.auth_mode === "public" ? (
            <span className="inline-flex items-center gap-1 rounded-full border border-status-warning/60 bg-status-warning/10 px-2 py-0.5 text-xs text-status-warning">
              <Globe className="h-3.5 w-3.5" /> Public
            </span>
          ) : (
            <span className="inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs text-muted-foreground">
              <KeyRound className="h-3.5 w-3.5" /> API key
            </span>
          ))}
        </div>
        {detail?.description && (
          <p className="text-sm text-muted-foreground -mt-4">{detail.description}</p>
        )}

        {error && (
          <div className="rounded-md border border-status-error/40 bg-status-error/5 px-4 py-2 text-sm text-status-error whitespace-pre-wrap">
            {error}
          </div>
        )}

        {detail === null && !error ? (
          <p className="text-sm text-muted-foreground">Loading model…</p>
        ) : detail !== null && (
          <>
            <Overview owner={owner} repo={repo} slug={slug} detail={detail}
              busy={busy} onPromote={promote} onRollback={rollback}
              onDeleteDeployment={removeDeployment}
              onDeploy={(version, profile, authMode) =>
                act("Deployment started", () =>
                  createDeployment(owner, repo, slug, {
                    version, auth_mode: authMode, resource_profile: profile,
                  }))} />

            <ModelMetrics owner={owner} repo={repo} slug={slug} />
            <HistoryCard history={history} />
            <TestConsole owner={owner} repo={repo} slug={slug} version={sigVersion} />
            <SampleCode owner={owner} repo={repo} slug={slug} version={sigVersion} />
            <ApiDocs owner={owner} repo={repo} slug={slug}
              version={activeVersion ?? sigVersion} deployment={deployment} />
            <KeysSection owner={owner} repo={repo} slug={slug}
              deployment={deployment} onChanged={load} />
            <VersionsSection versions={versions} deployment={deployment}
              busy={busy} onPromote={promote} />
          </>
        )}
      </div>
    </AppNav>
  );
}

function Overview({ owner, repo, slug, detail, busy, onPromote, onRollback, onDeleteDeployment, onDeploy }: {
  owner: string; repo: string; slug: string;
  detail: ServedModelDetail;
  busy: boolean;
  onPromote: (version: number) => void;
  onRollback: () => void;
  onDeleteDeployment: () => void;
  onDeploy: (version: number | undefined, profile: ResourceProfile, authMode: ServingAuthMode) => void;
}) {
  const d = detail.deployment;
  const style = d ? DEPLOYMENT_STATUS_STYLE[d.status] : null;
  const activeVersion = d?.active_version != null
    ? detail.versions.find((v) => v.version === d.active_version) ?? null : null;
  const external = servingExternalBase(owner, repo, slug);
  const cluster = servingClusterBase(owner, repo, slug);

  const candidates = detail.versions
    .filter((v) => v.validation_status === "valid" && v.version !== d?.active_version)
    .sort((a, b) => b.version - a.version);
  const [picked, setPicked] = useState<number | "">("");

  // Deploy CTA (no deployment yet).
  const validVersions = detail.versions
    .filter((v) => v.validation_status === "valid")
    .sort((a, b) => b.version - a.version);
  const [deployVersion, setDeployVersion] = useState<number | "">("");
  const [profile, setProfile] = useState<ResourceProfile>("small");
  const [authMode, setAuthMode] = useState<ServingAuthMode>("api_key");

  return (
    <Card>
      <CardContent className="space-y-4">
        {d && style ? (
          <>
            <div className="flex flex-wrap items-center gap-3 text-sm">
              <span className="flex items-center gap-1.5 font-medium">
                <StatusDot status={style.tone} pulse={style.pulse} label={style.label} /> {style.label}
              </span>
              {d.status_message && (
                <span className="text-muted-foreground">{d.status_message}</span>
              )}
              {d.active_version != null && (
                <span className="rounded-full border px-2 py-0.5 text-xs text-muted-foreground">
                  v{d.active_version}{activeVersion ? ` · ${activeVersion.flavor}` : ""}
                </span>
              )}
              <span className="text-xs text-muted-foreground">profile {d.resource_profile}</span>
            </div>

            <div className="space-y-1.5 text-sm">
              <EndpointRow label="External" url={external} />
              <EndpointRow label="In-cluster" url={cluster}
                note="resolves from workloads running inside the cluster" />
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {candidates.length > 0 && (
                <span className="flex items-center gap-1.5">
                  <select value={picked}
                    onChange={(e) => setPicked(e.target.value === "" ? "" : Number(e.target.value))}
                    className="rounded-md border bg-background px-2 py-1.5 text-sm">
                    <option value="">Promote to…</option>
                    {candidates.map((v) => (
                      <option key={v.id} value={v.version}>v{v.version} ({v.flavor})</option>
                    ))}
                  </select>
                  <button onClick={() => picked !== "" && onPromote(picked)}
                    disabled={busy || picked === ""}
                    className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90 disabled:opacity-50">
                    <ArrowUpCircle className="h-4 w-4" /> Promote
                  </button>
                </span>
              )}
              <button onClick={onRollback} disabled={busy}
                title="Roll back to the previously active version"
                className="inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm hover:bg-secondary disabled:opacity-50">
                <RotateCcw className="h-4 w-4" /> Rollback
              </button>
              <button onClick={onDeleteDeployment} disabled={busy}
                className="ml-auto inline-flex items-center gap-1.5 rounded-md border border-status-error/40 text-status-error px-3 py-1.5 text-sm hover:bg-status-error/10 disabled:opacity-50">
                <Trash2 className="h-4 w-4" /> Delete deployment
              </button>
            </div>
          </>
        ) : (
          <div className="space-y-3">
            <p className="text-sm text-muted-foreground">
              No deployment — this model is registered but not serving.
            </p>
            {validVersions.length === 0 ? (
              <p className="text-sm text-muted-foreground">
                Register a valid version first (Deploy Model wizard on the project page).
              </p>
            ) : (
              <div className="flex flex-wrap items-end gap-2">
                <label className="block text-sm">
                  <span className="block text-muted-foreground mb-1">Version</span>
                  <select value={deployVersion}
                    onChange={(e) => setDeployVersion(e.target.value === "" ? "" : Number(e.target.value))}
                    className="rounded-md border bg-background px-2 py-1.5 text-sm">
                    <option value="">latest (v{validVersions[0].version})</option>
                    {validVersions.map((v) => (
                      <option key={v.id} value={v.version}>v{v.version} ({v.flavor})</option>
                    ))}
                  </select>
                </label>
                <label className="block text-sm">
                  <span className="block text-muted-foreground mb-1">Profile</span>
                  <select value={profile} onChange={(e) => setProfile(e.target.value as ResourceProfile)}
                    className="rounded-md border bg-background px-2 py-1.5 text-sm">
                    {RESOURCE_PROFILES.map((p) => (
                      <option key={p.id} value={p.id}>{p.label} ({p.detail})</option>
                    ))}
                  </select>
                </label>
                <label className="block text-sm">
                  <span className="block text-muted-foreground mb-1">Auth</span>
                  <select value={authMode} onChange={(e) => setAuthMode(e.target.value as ServingAuthMode)}
                    className="rounded-md border bg-background px-2 py-1.5 text-sm">
                    <option value="api_key">API key</option>
                    <option value="public">Public (needs approval)</option>
                  </select>
                </label>
                <button
                  onClick={() => onDeploy(deployVersion === "" ? undefined : deployVersion, profile, authMode)}
                  disabled={busy}
                  className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90 disabled:opacity-50">
                  <Rocket className="h-4 w-4" /> Deploy
                </button>
              </div>
            )}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function EndpointRow({ label, url, note }: { label: string; url: string; note?: string }) {
  return (
    <div className="flex items-center gap-2">
      <span className="w-20 shrink-0 text-xs text-muted-foreground">{label}</span>
      <code className="rounded border bg-background/60 px-2 py-1 font-mono text-xs truncate" title={note}>
        {url}
      </code>
      <CopyButton text={url} title={`Copy the ${label.toLowerCase()} URL`} />
    </div>
  );
}

function HistoryCard({ history }: { history: DeployHistoryEntry[] }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle as="h2" className="flex items-center gap-2">
          <History className="h-4 w-4 text-primary" /> Deploy history
        </CardTitle>
      </CardHeader>
      <CardContent>
        {history.length === 0 ? (
          <p className="text-sm text-muted-foreground">No deploy actions yet.</p>
        ) : (
          <div className="overflow-x-auto rounded-md border">
            <table className="w-full text-xs">
              <thead>
                <tr className="border-b bg-background/60 text-left text-muted-foreground">
                  <th className="px-3 py-1.5 font-medium">Action</th>
                  <th className="px-3 py-1.5 font-medium">Version</th>
                  <th className="px-3 py-1.5 font-medium">Status</th>
                  <th className="px-3 py-1.5 font-medium">Message</th>
                  <th className="px-3 py-1.5 font-medium">When</th>
                  <th className="px-3 py-1.5 font-medium">By</th>
                </tr>
              </thead>
              <tbody>
                {history.map((h, i) => (
                  <tr key={`${h.started_at}-${i}`} className="border-b last:border-0">
                    <td className="px-3 py-1.5">{h.action}</td>
                    <td className="px-3 py-1.5 font-mono">{h.version != null ? `v${h.version}` : "—"}</td>
                    <td className="px-3 py-1.5">
                      <span className="inline-flex items-center gap-1">
                        <StatusDot status={HISTORY_DOT[h.status]} /> {h.status}
                      </span>
                    </td>
                    <td className="px-3 py-1.5 text-muted-foreground max-w-72 truncate" title={h.message ?? undefined}>
                      {h.message || "—"}
                    </td>
                    <td className="px-3 py-1.5 text-muted-foreground" title={h.finished_at ?? undefined}>
                      {new Date(h.started_at).toLocaleString()}
                    </td>
                    <td className="px-3 py-1.5 text-muted-foreground">{h.actor || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
