"use client";

import { useEffect, useRef, useState } from "react";
import {
  ArrowLeft, Check, ExternalLink, Loader2, Rocket, TriangleAlert, X,
} from "lucide-react";
import { DialogClose, DialogTitle, Modal, UNSAVED_CHANGES, type ConfirmOptions, StatusDot, useToast } from "@catalyst/ui";
import {
  createDeployment, createServedModel, createServingKey, createVersionFromForge,
  createVersionFromRuntime, getDeployment, promoteDeployment, uploadServingVersion,
  type Deployment, type MintedServingKey, type ResourceProfile, type ServingAuthMode,
  type ServingVersion,
} from "@/lib/api";
import { ApiError } from "@/lib/session";
import {
  DEPLOYMENT_STATUS_STYLE, isBareBooster, MODEL_SLUG_RE, RESOURCE_PROFILES,
  servingExternalBase, slugifyModelName,
} from "@/lib/serving";
import type { Workload } from "@/lib/workload";
import {
  PackageArtifact, RepoArtifact, RuntimeArtifact, SourceStep, UploadArtifact,
  type DeploySource,
} from "@/components/serving/deploy-artifact-steps";
import { RevealOnceKey } from "@/components/serving/reveal-once-key";
import { CopyButton } from "@/components/serving/copy-button";

type Step = "source" | "artifact" | "configure" | "deploy";

type StepStatus = "pending" | "active" | "done" | "failed" | "skipped";
interface DeployStepState { status: StepStatus; detail?: string; }
type DeployStepKey = "model" | "version" | "deployment" | "key" | "wait";

const DEPLOY_STEPS: { key: DeployStepKey; label: string }[] = [
  { key: "model", label: "Register the model" },
  { key: "version", label: "Validate & register the version" },
  { key: "deployment", label: "Create the deployment" },
  { key: "key", label: "Mint the first API key" },
  { key: "wait", label: "Wait for the endpoint to come up" },
];

const initialSteps = (): Record<DeployStepKey, DeployStepState> => ({
  model: { status: "pending" }, version: { status: "pending" },
  deployment: { status: "pending" }, key: { status: "pending" }, wait: { status: "pending" },
});

const CLOSE_WITH_KEY: ConfirmOptions = {
  title: "Have you copied the API key?",
  description: "It is shown only once and cannot be read again after you close this window.",
  confirmLabel: "Close",
  cancelLabel: "Go back",
  destructive: true,
};
const CLOSE_BEFORE_KEY: ConfirmOptions = {
  title: "Close while the model is deploying?",
  description: "The deployment continues, but you will not see its first API key.",
  confirmLabel: "Close anyway",
  cancelLabel: "Keep watching",
  destructive: true,
};

/**
 * Deploy Model wizard: source → artifact → configure → deploy
 * (spec: Model Serving frontend, Deliverable 2). Follows NewWorkloadDialog's
 * step/footer/back conventions. The whole flow — register, validate, deploy,
 * first key — is designed to finish in well under five minutes.
 */
export function DeployModelDialog({ owner, repo, runtimes, onClose, onDeployed }: {
  owner: string;
  repo: string;
  /** The caller's RUNNING Development Workloads — PV-source candidates. */
  runtimes: Workload[];
  onClose: () => void;
  /** Fired whenever server state changed (model registered, deployment made). */
  onDeployed: () => void;
}) {
  const toast = useToast();
  const [step, setStep] = useState<Step>("source");
  const [source, setSource] = useState<DeploySource | null>(null);

  // Artifact state (per source; signature shared).
  const [file, setFile] = useState<File | null>(null);
  const [signature, setSignature] = useState("");
  const [runtimeId, setRuntimeId] = useState("");
  const [pvSelected, setPvSelected] = useState<string | null>(null);
  const [repoPath, setRepoPath] = useState("");
  const [repoRef, setRepoRef] = useState("");
  const [pkg, setPkg] = useState("");
  const [pkgVersion, setPkgVersion] = useState("");
  const [pkgFile, setPkgFile] = useState("");

  // Configure state.
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [slugDirty, setSlugDirty] = useState(false);
  const [description, setDescription] = useState("");
  const [profile, setProfile] = useState<ResourceProfile>("small");
  const [authMode, setAuthMode] = useState<ServingAuthMode>("api_key");

  // Deploy state.
  const [steps, setSteps] = useState(initialSteps());
  const [running, setRunning] = useState(false);
  const [rejection, setRejection] = useState<string | null>(null);
  const [retryable, setRetryable] = useState(false);
  const [fatal, setFatal] = useState<string | null>(null);
  const [minted, setMinted] = useState<MintedServingKey | null>(null);
  const [finalStatus, setFinalStatus] = useState<Deployment | null>(null);
  const alive = useRef(true);
  useEffect(() => () => { alive.current = false; }, []);

  useEffect(() => {
    if (!slugDirty) setSlug(slugifyModelName(name));
  }, [name, slugDirty]);

  const setStepState = (key: DeployStepKey, status: StepStatus, detail?: string) =>
    setSteps((prev) => ({ ...prev, [key]: { status, detail } }));

  const artifactFilename = (): string =>
    source === "upload" ? (file?.name ?? "")
      : source === "runtime" ? (pvSelected ?? "")
      : source === "repo" ? repoPath
      : pkgFile;

  const signatureRequired = isBareBooster(artifactFilename());

  const signatureError = (): string | null => {
    if (!signature.trim()) {
      return signatureRequired
        ? "Bare booster files need a signature JSON — the artifact has no embedded schema."
        : null;
    }
    try {
      JSON.parse(signature);
      return null;
    } catch {
      return "Signature is not valid JSON.";
    }
  };

  const artifactBlocked = (): string | null => {
    if (source === "upload" && !file) return "Pick a file to upload.";
    if (source === "runtime" && (!runtimeId || !pvSelected)) return "Pick a Runtime and a file on its volume.";
    if (source === "repo" && !repoPath.trim()) return "Enter the path of the artifact in the repo.";
    if (source === "package" && !pkg.trim()) return "Name the package.";
    return signatureError();
  };

  const configureBlocked = (): string | null => {
    if (!name.trim()) return "Name the model.";
    if (!MODEL_SLUG_RE.test(slug)) {
      return "Slug must be lowercase, start with a letter, and use only letters, numbers, and dashes (max 63 chars).";
    }
    return null;
  };

  /** Register the version from whichever source was chosen. */
  const registerVersion = async (): Promise<ServingVersion> => {
    const sig = signature.trim() || undefined;
    switch (source) {
      case "upload":
        return uploadServingVersion(owner, repo, slug, {
          file: file!, signature: sig, source: "upload", sourceDetail: file!.name,
        });
      case "runtime":
        return createVersionFromRuntime(owner, repo, slug, {
          runtime_id: runtimeId, path: pvSelected!, signature: sig,
        });
      case "repo":
        return createVersionFromForge(owner, repo, slug, {
          kind: "repo", path: repoPath.trim(),
          ...(repoRef.trim() ? { ref: repoRef.trim() } : {}), signature: sig,
        });
      default:
        return createVersionFromForge(owner, repo, slug, {
          kind: "package", package: pkg.trim(),
          ...(pkgVersion.trim() ? { package_version: pkgVersion.trim() } : {}),
          ...(pkgFile.trim() ? { package_file: pkgFile.trim() } : {}), signature: sig,
        });
    }
  };

  const runDeploy = async () => {
    setStep("deploy");
    setRunning(true);
    setRejection(null); setRetryable(false); setFatal(null); setFinalStatus(null);
    setSteps(initialSteps());
    try {
      // 1 — register the model (409 slug-exists → reuse it; version becomes vNext).
      setStepState("model", "active");
      try {
        await createServedModel(owner, repo, {
          name: name.trim(), slug, ...(description.trim() ? { description: description.trim() } : {}),
        });
        setStepState("model", "done");
      } catch (e) {
        if (e instanceof ApiError && e.status === 409) {
          setStepState("model", "done", `Slug "${slug}" already exists — adding a version to it.`);
        } else {
          throw e;
        }
      }
      onDeployed();

      // 2 — register + validate the version (sandbox load-check: 10–40 s).
      setStepState("version", "active", "Validating artifact… this can take 10–40 s.");
      let version: ServingVersion;
      try {
        version = await registerVersion();
      } catch (e) {
        if (e instanceof ApiError && e.status === 400) {
          setStepState("version", "failed");
          setRejection(e.message);
          return;
        }
        if (e instanceof ApiError && e.status === 502) {
          setStepState("version", "failed", e.message);
          setRetryable(true);
          return;
        }
        throw e;
      }
      if (version.validation_status === "rejected") {
        setStepState("version", "failed");
        setRejection(version.validation_message || "The artifact was rejected by validation.");
        return;
      }
      setStepState("version", "done", `v${version.version} · ${version.flavor}`);

      // 3 — create the deployment (409 = one already exists → promote instead).
      setStepState("deployment", "active");
      try {
        await createDeployment(owner, repo, slug, {
          version: version.version, auth_mode: authMode, resource_profile: profile,
        });
        setStepState("deployment", "done");
      } catch (e) {
        if (e instanceof ApiError && e.status === 409) {
          await promoteDeployment(owner, repo, slug, version.version);
          setStepState("deployment", "done", `Existing deployment — promoting to v${version.version}.`);
        } else if (e instanceof ApiError && e.status === 429) {
          setStepState("deployment", "failed", e.message);
          setFatal(`Deployment quota reached: ${e.message}`);
          return;
        } else {
          throw e;
        }
      }
      onDeployed();

      // 4 — first API key (api_key mode only; "default").
      if (authMode === "api_key") {
        setStepState("key", "active");
        try {
          setMinted(await createServingKey(owner, repo, slug, { name: "default" }));
          setStepState("key", "done");
        } catch (e) {
          // Non-fatal (e.g. reused model already has a "default" key).
          setStepState("key", "skipped", (e as Error).message);
        }
      } else {
        setStepState("key", "skipped", "Public endpoint — no key needed.");
      }

      // 5 — poll until healthy/failed (3 s cadence, ~5 min ceiling).
      setStepState("wait", "active");
      for (let i = 0; i < 100; i++) {
        if (!alive.current) return;
        let d: Deployment | null = null;
        try { d = await getDeployment(owner, repo, slug); } catch { /* transient */ }
        if (d) {
          setFinalStatus(d);
          if (d.status === "healthy") {
            setStepState("wait", "done");
            toast.success(`${name.trim() || slug} is live`);
            onDeployed();
            return;
          }
          if (d.status === "failed") {
            setStepState("wait", "failed", d.status_message ?? undefined);
            setFatal(d.status_message || "The deployment failed to come up.");
            onDeployed();
            return;
          }
          setStepState("wait", "active",
            `${DEPLOYMENT_STATUS_STYLE[d.status].label}${d.status_message ? ` — ${d.status_message}` : "…"}`);
        }
        await new Promise((r) => setTimeout(r, 3000));
      }
      setStepState("wait", "active", "Still deploying — you can close this and watch the tile.");
    } catch (e) {
      const msg = (e as Error).message;
      setFatal(msg);
      toast.error(msg);
      setSteps((prev) => {
        const firstActive = DEPLOY_STEPS.find((s) => prev[s.key].status === "active");
        return firstActive ? { ...prev, [firstActive.key]: { status: "failed", detail: msg } } : prev;
      });
    } finally {
      setRunning(false);
    }
  };

  // Closing must not lose the key, which is shown once, or typed input.
  const dirty = step !== "deploy" && Boolean(
    file || pvSelected || [signature, repoPath, repoRef, pkg, name, description].some((v) => v.trim()));
  const keyPending = running && !minted && authMode === "api_key" &&
    (steps.key.status === "pending" || steps.key.status === "active");
  const guard = minted ? CLOSE_WITH_KEY : keyPending ? CLOSE_BEFORE_KEY : dirty ? UNSAVED_CHANGES : null;

  const succeeded = finalStatus?.status === "healthy";
  const externalUrl = servingExternalBase(owner, repo, slug);
  const back = () =>
    setStep(step === "deploy" ? "configure" : step === "configure" ? "artifact" : "source");

  const footerBlocked =
    step === "source" ? (source ? null : "Pick a source.")
      : step === "artifact" ? artifactBlocked()
      : step === "configure" ? configureBlocked()
      : null;

  return (
    <Modal onClose={onClose} guard={guard} className="max-w-2xl max-h-[88vh] flex flex-col">
      <div className="flex items-center gap-2 p-3 border-b">
        {step !== "source" && !(step === "deploy" && running) && !succeeded && (
          <button onClick={back} title="Back" className="p-1 rounded hover:bg-secondary">
            <ArrowLeft className="h-4 w-4" />
          </button>
        )}
        <Rocket className="h-4 w-4 text-primary" />
        <DialogTitle className="text-base leading-normal">Deploy Model</DialogTitle>
        <span className="text-xs text-muted-foreground">{owner}/{repo}</span>
        <DialogClose className="ml-auto p-1 rounded hover:bg-secondary" aria-label="Close">
          <X className="h-4 w-4" />
        </DialogClose>
      </div>

      <div className="flex-1 overflow-auto p-4">
        {step === "source" && (
          <SourceStep selected={source}
            onSelect={(s) => { setSource(s); setStep("artifact"); }} />
        )}

        {step === "artifact" && source === "upload" && (
          <UploadArtifact file={file} setFile={setFile}
            signature={signature} setSignature={setSignature} />
        )}
        {step === "artifact" && source === "runtime" && (
          <RuntimeArtifact runtimes={runtimes}
            runtimeId={runtimeId} setRuntimeId={setRuntimeId}
            selected={pvSelected} onSelect={setPvSelected}
            signature={signature} setSignature={setSignature} />
        )}
        {step === "artifact" && source === "repo" && (
          <RepoArtifact path={repoPath} setPath={setRepoPath}
            gitRef={repoRef} setGitRef={setRepoRef}
            signature={signature} setSignature={setSignature} />
        )}
        {step === "artifact" && source === "package" && (
          <PackageArtifact pkg={pkg} setPkg={setPkg}
            version={pkgVersion} setVersion={setPkgVersion}
            file={pkgFile} setFile={setPkgFile}
            signature={signature} setSignature={setSignature} />
        )}

        {step === "configure" && (
          <ConfigureStep name={name} setName={setName}
            slug={slug}
            // Light live sanitize only — full-strength slugify would eat the
            // dash mid-keystroke. MODEL_SLUG_RE still gates Deploy.
            setSlug={(v) => {
              setSlugDirty(true);
              setSlug(v.toLowerCase().replace(/[^a-z0-9-]+/g, "-").slice(0, 63));
            }}
            description={description} setDescription={setDescription}
            profile={profile} setProfile={setProfile}
            authMode={authMode} setAuthMode={setAuthMode} />
        )}

        {step === "deploy" && (
          <div className="space-y-4">
            <ol className="space-y-2">
              {DEPLOY_STEPS.map((s) => {
                const st = steps[s.key];
                return (
                  <li key={s.key} className="flex items-start gap-2 text-sm">
                    <span className="mt-0.5 shrink-0">
                      {st.status === "done" ? <Check className="h-4 w-4 text-status-success" />
                        : st.status === "failed" ? <TriangleAlert className="h-4 w-4 text-status-error" />
                        : st.status === "active" ? <Loader2 className="h-4 w-4 text-primary animate-spin" />
                        : <span className="inline-block h-4 w-4 rounded-full border" />}
                    </span>
                    <span className={st.status === "pending" || st.status === "skipped"
                      ? "text-muted-foreground" : ""}>
                      {s.label}
                      {st.detail && (
                        <span className="block text-xs text-muted-foreground">{st.detail}</span>
                      )}
                    </span>
                  </li>
                );
              })}
            </ol>

            {rejection && (
              <div className="space-y-2">
                <div className="rounded-md border border-status-error/40 bg-status-error/5 px-3 py-2 text-sm text-status-error">
                  <p className="font-medium mb-1">The artifact was rejected by validation:</p>
                  <pre className="whitespace-pre-wrap font-mono text-xs">{rejection}</pre>
                </div>
                <button onClick={() => setStep("artifact")}
                  className="inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm hover:bg-secondary">
                  <ArrowLeft className="h-4 w-4" /> Back to artifact
                </button>
              </div>
            )}

            {retryable && (
              <div className="space-y-2">
                <div className="rounded-md border border-status-warning/50 bg-status-warning/5 px-3 py-2 text-sm text-status-warning">
                  The validation service had an internal failure — this is not a problem with your
                  artifact. Retrying usually works.
                </div>
                <button onClick={runDeploy}
                  className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90">
                  Retry
                </button>
              </div>
            )}

            {fatal && !rejection && !retryable && (
              <div className="rounded-md border border-status-error/40 bg-status-error/5 px-3 py-2 text-sm text-status-error whitespace-pre-wrap">
                {fatal}
              </div>
            )}

            {minted && <RevealOnceKey minted={minted} />}

            {succeeded && (
              <div className="rounded-md border border-status-success/40 bg-status-success/5 p-3 space-y-2 text-sm">
                <p className="flex items-center gap-1.5 font-medium">
                  <StatusDot status="success" /> {name.trim() || slug} is serving.
                </p>
                <div className="flex items-center gap-2">
                  <code className="flex-1 rounded border bg-background/60 px-2 py-1.5 font-mono text-xs break-all">
                    {externalUrl}
                  </code>
                  <CopyButton text={externalUrl} title="Copy the endpoint URL" />
                </div>
                <a href={`/projects/${owner}/${repo}/models/${slug}`}
                  className="inline-flex items-center gap-1.5 text-primary hover:underline">
                  Open model page <ExternalLink className="h-3.5 w-3.5" />
                </a>
              </div>
            )}
          </div>
        )}
      </div>

      {/* Review strip — pinned, NewWorkloadDialog conventions. */}
      {step !== "deploy" && (
        <div className="border-t p-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
          <span className="text-muted-foreground">
            {source ? { upload: "Upload", runtime: "From Runtime", repo: "From repo", package: "Package" }[source]
              : "Choose a source"}
          </span>
          <span className="text-muted-foreground">·</span>
          <span className="font-mono text-xs">{slug || "unnamed"}</span>
          <span className="text-muted-foreground">·</span>
          <span className="text-muted-foreground">
            {RESOURCE_PROFILES.find((p) => p.id === profile)?.detail} · {authMode === "api_key" ? "API key" : "Public"}
          </span>
          <div className="ml-auto flex items-center gap-2">
            {footerBlocked && step !== "source" && (
              <span className="text-xs text-muted-foreground max-w-xs text-right">{footerBlocked}</span>
            )}
            {step === "configure" ? (
              <button onClick={runDeploy} disabled={!!footerBlocked || running}
                title={footerBlocked ?? "Register, validate, and deploy"}
                className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90 disabled:opacity-50">
                <Rocket className="h-4 w-4" /> Deploy
              </button>
            ) : (
              <button
                onClick={() => setStep(step === "source" ? "artifact" : "configure")}
                disabled={!!footerBlocked}
                className="rounded-md border px-3 py-1.5 text-sm hover:bg-secondary disabled:opacity-50">
                Next
              </button>
            )}
          </div>
        </div>
      )}
    </Modal>
  );
}

/** Step 3 — name/slug/description + resource profile + auth mode. */
function ConfigureStep({ name, setName, slug, setSlug, description, setDescription, profile, setProfile, authMode, setAuthMode }: {
  name: string; setName: (v: string) => void;
  slug: string; setSlug: (v: string) => void;
  description: string; setDescription: (v: string) => void;
  profile: ResourceProfile; setProfile: (v: ResourceProfile) => void;
  authMode: ServingAuthMode; setAuthMode: (v: ServingAuthMode) => void;
}) {
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-3">
        <label className="block text-sm">
          <span className="block text-muted-foreground mb-1">Model name</span>
          <input value={name} onChange={(e) => setName(e.target.value)} spellCheck={false}
            placeholder="Churn predictor"
            className="rounded-md border bg-background px-3 py-1.5 text-sm w-52" />
        </label>
        <label className="block text-sm">
          <span className="block text-muted-foreground mb-1">Slug (endpoint path)</span>
          <input value={slug} onChange={(e) => setSlug(e.target.value)} spellCheck={false}
            placeholder="churn-predictor"
            className="rounded-md border bg-background px-3 py-1.5 text-sm w-52 font-mono" />
        </label>
      </div>
      <label className="block text-sm">
        <span className="block text-muted-foreground mb-1">Description (optional)</span>
        <input value={description} onChange={(e) => setDescription(e.target.value)}
          placeholder="What it predicts, trained on what"
          className="w-full rounded-md border bg-background px-3 py-1.5 text-sm" />
      </label>

      <div>
        <span className="block text-sm text-muted-foreground mb-1">Resource profile</span>
        <div className="flex gap-2">
          {RESOURCE_PROFILES.map((p) => (
            <button key={p.id} type="button" onClick={() => setProfile(p.id)} aria-pressed={profile === p.id}
              className={"flex-1 rounded-md border px-3 py-2 text-left transition " +
                (profile === p.id ? "border-primary bg-primary/10" : "bg-background hover:bg-secondary")}>
              <span className="block text-sm font-medium">{p.label}</span>
              <span className="block text-xs text-muted-foreground">{p.detail}</span>
            </button>
          ))}
        </div>
      </div>

      <div>
        <span className="block text-sm text-muted-foreground mb-1">Authentication</span>
        <div className="space-y-1.5">
          <button type="button" onClick={() => setAuthMode("api_key")} aria-pressed={authMode === "api_key"}
            className={"w-full rounded-md border px-3 py-2 text-left transition " +
              (authMode === "api_key" ? "border-primary bg-primary/10" : "bg-background hover:bg-secondary")}>
            <span className="font-medium text-sm">API key</span>
            <span className="block text-xs text-muted-foreground">
              Callers send an X-API-Key header. A first key named &ldquo;default&rdquo; is minted for you.
            </span>
          </button>
          <button type="button" onClick={() => setAuthMode("public")} aria-pressed={authMode === "public"}
            className={"w-full rounded-md border px-3 py-2 text-left transition " +
              (authMode === "public" ? "border-status-warning bg-status-warning/10" : "bg-background hover:bg-secondary")}>
            <span className="font-medium text-sm">Public</span>
            <span className="block text-xs text-muted-foreground">
              Anyone with the URL can call it — requires platform + workspace-admin approval.
            </span>
          </button>
        </div>
      </div>
    </div>
  );
}
