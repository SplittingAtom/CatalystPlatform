"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { ArrowUpCircle, Rocket, X } from "lucide-react";
import { DIALOG_OVERLAY, DIALOG_SURFACE, EmptyState, cn, useConfirm, useToast } from "@catalyst/ui";
import {
  deleteServedModel, getServedModel, promoteDeployment,
  type ServedModel, type ServingVersion,
} from "@/lib/api";
import { ModelTile } from "@/components/serving/model-tile";

/**
 * The Models tab body: tile grid of the project's Deployed Models.
 * The LIST is fetched by WorkloadsSection (the tab badge needs the count
 * whichever tab is active) and passed down; this component owns the per-tile
 * actions and the small Promote dialog.
 */
export function ModelsGrid({ owner, repo, models, onRefresh, onDeploy, onError }: {
  owner: string;
  repo: string;
  /** null while the first fetch is in flight. */
  models: ServedModel[] | null;
  onRefresh: () => void;
  onDeploy: () => void;
  onError: (m: string) => void;
}) {
  const router = useRouter();
  const toast = useToast();
  const confirm = useConfirm();
  const [promoteFor, setPromoteFor] = useState<ServedModel | null>(null);

  const open = (m: ServedModel) =>
    router.push(`/projects/${owner}/${repo}/models/${m.slug}`);

  const remove = async (m: ServedModel) => {
    const warning = m.deployment
      ? "Its deployment is still live — the platform will refuse until the deployment is deleted (from the model page)."
      : "Registered versions and history will be removed.";
    if (!(await confirm({
      title: `Delete Deployed Model "${m.name}"?`,
      description: warning,
      confirmLabel: "Delete model",
      destructive: true,
    }))) return;
    try {
      await deleteServedModel(owner, repo, m.slug);
      toast.success("Model deleted");
      onRefresh();
    } catch (e) {
      const msg = (e as Error).message;
      onError(msg); toast.error(msg);
    }
  };

  if (models === null) {
    return <p className="text-sm text-muted-foreground">Loading Deployed Models…</p>;
  }

  if (models.length === 0) {
    return (
      <EmptyState icon={<Rocket />} title="No Deployed Models"
        description="Deploy a trained ML model as a versioned REST endpoint — validated artifacts, API keys, promote and rollback."
        action={
          <button onClick={onDeploy}
            className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90">
            <Rocket className="h-4 w-4" /> Deploy Model
          </button>
        } />
    );
  }

  return (
    <>
      <div className="grid gap-3 grid-cols-1 min-[900px]:grid-cols-2 xl:grid-cols-3">
        {models.map((m) => (
          <ModelTile key={m.id} model={m} owner={owner} repo={repo}
            actions={{ open, promote: setPromoteFor, remove }} />
        ))}
      </div>
      {promoteFor && (
        <PromoteDialog owner={owner} repo={repo} model={promoteFor}
          onClose={() => setPromoteFor(null)}
          onDone={() => { setPromoteFor(null); onRefresh(); }} />
      )}
    </>
  );
}

/** Pick a valid version and promote the model's deployment to it. */
function PromoteDialog({ owner, repo, model, onClose, onDone }: {
  owner: string; repo: string; model: ServedModel;
  onClose: () => void; onDone: () => void;
}) {
  const toast = useToast();
  const [versions, setVersions] = useState<ServingVersion[] | null>(null);
  const [picked, setPicked] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const active = model.deployment?.active_version ?? null;

  useEffect(() => {
    getServedModel(owner, repo, model.slug)
      .then((d) => setVersions(d.versions))
      .catch((e) => setError((e as Error).message));
  }, [owner, repo, model.slug]);

  const candidates = (versions ?? [])
    .filter((v) => v.validation_status === "valid" && v.version !== active)
    .sort((a, b) => b.version - a.version);

  const promote = async () => {
    if (picked == null) return;
    setBusy(true); setError(null);
    try {
      await promoteDeployment(owner, repo, model.slug, picked);
      toast.success(`Promoting ${model.name} to v${picked}…`);
      onDone();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className={cn(DIALOG_OVERLAY, "flex items-center justify-center p-4")}>
      <div className={cn(DIALOG_SURFACE, "w-full max-w-md")}>
        <div className="flex items-center gap-2 p-3 border-b">
          <ArrowUpCircle className="h-4 w-4 text-primary" />
          <span className="font-semibold">Promote — {model.name}</span>
          <button onClick={onClose} className="ml-auto p-1 rounded hover:bg-secondary">
            <X className="h-4 w-4" />
          </button>
        </div>
        <div className="p-4 space-y-3 text-sm">
          {error && (
            <div className="rounded-md border border-status-error/40 bg-status-error/5 px-3 py-2 text-status-error whitespace-pre-wrap">
              {error}
            </div>
          )}
          {active != null && (
            <p className="text-muted-foreground">Currently serving v{active}.</p>
          )}
          {versions === null ? (
            <p className="text-muted-foreground">Loading versions…</p>
          ) : candidates.length === 0 ? (
            <p className="text-muted-foreground">
              No other valid version to promote — register a new version from the model page.
            </p>
          ) : (
            <div className="space-y-1.5">
              {candidates.map((v) => (
                <button key={v.id} onClick={() => setPicked(v.version)} aria-pressed={picked === v.version}
                  className={"w-full flex items-center gap-2 rounded-md border px-3 py-2 text-left transition " +
                    (picked === v.version ? "border-primary bg-primary/10" : "bg-background hover:bg-secondary")}>
                  <span className="font-medium">v{v.version}</span>
                  <span className="text-xs text-muted-foreground">{v.flavor} · {v.source}</span>
                </button>
              ))}
            </div>
          )}
        </div>
        <div className="border-t p-3 flex justify-end">
          <button onClick={promote} disabled={busy || picked == null}
            className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90 disabled:opacity-50">
            <ArrowUpCircle className="h-4 w-4" /> {busy ? "Promoting…" : "Promote"}
          </button>
        </div>
      </div>
    </div>
  );
}
