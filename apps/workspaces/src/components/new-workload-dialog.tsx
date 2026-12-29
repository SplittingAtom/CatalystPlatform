"use client";

import { useEffect, useMemo, useState } from "react";
import { ArrowLeft, Boxes, Check, Plus, X } from "lucide-react";
import { DialogClose, DialogTitle, Modal, UNSAVED_CHANGES, StatusDot, useToast } from "@catalyst/ui";
import {
  getAdminContainers, getContainers, getPackages, getWorkloadQuota, provisionWorkload,
  type AccessTier, type Container, type Package, type WorkloadQuota,
} from "@/lib/api";
import { WORKLOAD_TYPES, WORKLOAD_TYPE_LABEL, type WorkloadType } from "@/lib/workload";
import { ProvisionProgress } from "@/components/provision-progress";
import { RepoAppConfig } from "@/components/repo-app-config";
import {
  buildAppCommand, findPreset,
  type AppContainerSlug, type AppPresetId,
} from "@/lib/app-presets";

/** Pre-filled values when the dialog is opened from Publish or a type tab. */
export interface NewWorkloadPrefill {
  type?: WorkloadType;
  subdomain?: string;
  containerId?: string;
}

const CPU_CHOICES = [0.5, 1, 2, 4, 8];
const RAM_CHOICES: [number, string][] = [
  [1024, "1 GiB"], [2048, "2 GiB"], [4096, "4 GiB"], [8192, "8 GiB"], [16384, "16 GiB"],
];

const supportsType = (c: Container, t: WorkloadType) =>
  (c.supported_types ?? ["development"]).includes(t);

const slugify = (s: string) =>
  s.toLowerCase().replace(/[^a-z0-9-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40);

/** First free `dev`, `dev-2`, … so a second Workload doesn't collide. */
function suggestLabel(existingNames: string[]): string {
  const taken = new Set(existingNames.map((n) => n.split("--").pop() ?? ""));
  if (!taken.has("dev")) return "dev";
  for (let i = 2; i < 100; i++) if (!taken.has(`dev-${i}`)) return `dev-${i}`;
  return "dev";
}

type Step = "type" | "container" | "configure";

/**
 * The single place a Workload is provisioned (spec e9523fa8 D3–D6).
 *
 * Replaces the inline panel that used to sit on top of the Project page. The
 * fields and their semantics are unchanged — what moves is WHERE they live,
 * which is what frees the page for the tile grid.
 */
export function NewWorkloadDialog({ owner, repo, prefill, existingNames, onClose, onProvisioned, onModelType }: {
  owner: string;
  repo: string;
  prefill?: NewWorkloadPrefill;
  /** Names of the project's current Workloads — used to suggest a free label. */
  existingNames: string[];
  onClose: () => void;
  /** A Workload was created (fires as soon as the POST lands, not on ready). */
  onProvisioned: () => void;
  /** Picking the Model type card hands off to the Deploy Model wizard —
   * Deployed Models are not runtimes, so this dialog never provisions them.
   * The caller closes this dialog and opens DeployModelDialog. */
  onModelType?: () => void;
}) {
  const toast = useToast();
  const [step, setStep] = useState<Step>(prefill?.type ? "container" : "type");
  // No default: the user must pick one of the type cards (unless prefilled).
  const [type, setType] = useState<WorkloadType | null>(prefill?.type ?? null);
  const [containers, setContainers] = useState<Container[] | null>(null);
  const [containerStatus, setContainerStatus] = useState<Record<string, string>>({});
  const [containerId, setContainerId] = useState(prefill?.containerId ?? "");
  const [packages, setPackages] = useState<Package[]>([]);
  const [quota, setQuota] = useState<WorkloadQuota | null>(null);

  const [suggested] = useState(() => suggestLabel(existingNames));
  const [label, setLabel] = useState(suggested);
  const [cpus, setCpus] = useState(1);
  const [memoryMb, setMemoryMb] = useState(2048);
  const [packageId, setPackageId] = useState("");
  const [storageGb, setStorageGb] = useState(5);
  const [subdomain, setSubdomain] = useState(prefill?.subdomain ?? "");
  const [accessTier, setAccessTier] = useState<AccessTier>("workspace");
  const [alwaysOn, setAlwaysOn] = useState(false);
  const [tokenQuota, setTokenQuota] = useState("");

  // Run-from-repo application source (vs deploying a Container image).
  const [appSource, setAppSource] = useState<"image" | "repo">("image");
  const [preset, setPreset] = useState<AppPresetId>("streamlit");
  const [customRuntime, setCustomRuntime] = useState<AppContainerSlug>("python-app");
  const [entryFile, setEntryFile] = useState("");
  const [appPort, setAppPort] = useState(findPreset("streamlit").defaultPort);
  const [appCommand, setAppCommand] = useState("");
  const [appCommandDirty, setAppCommandDirty] = useState(false);
  const [appHealthPath, setAppHealthPath] = useState(findPreset("streamlit").healthPath ?? "");

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [createdId, setCreatedId] = useState<string | null>(null);

  useEffect(() => {
    getContainers().then(setContainers).catch((e) => setError((e as Error).message));
    getPackages().then(setPackages).catch(() => { /* optional */ });
    getAdminContainers()
      .then((rows) => setContainerStatus(Object.fromEntries(rows.map((r) => [r.id, r.status]))))
      .catch(() => { /* build status is a nice-to-have */ });
    getWorkloadQuota().then(setQuota).catch(() => setQuota(null));
  }, []);

  const forType = useMemo(
    () => (type ? (containers ?? []).filter((c) => supportsType(c, type)) : []),
    [containers, type],
  );

  const isApp = type === "application";
  const isAgent = type === "agent";
  const isRepoApp = isApp && appSource === "repo";

  // Run-from-repo picks its Container by preset, not from the list.
  const repoSlug: AppContainerSlug =
    preset === "custom" ? customRuntime : findPreset(preset).containerSlug;

  // Keep the container selection valid when the type (or the catalog) changes.
  useEffect(() => {
    if (isRepoApp) {
      const match = forType.find((c) => c.slug === repoSlug);
      setContainerId(match?.id ?? "");
      return;
    }
    if (!forType.some((c) => c.id === containerId)) setContainerId(forType[0]?.id ?? "");
  }, [forType, containerId, isRepoApp, repoSlug]);

  const container = forType.find((c) => c.id === containerId) ?? null;

  const limit = (type && quota?.limits[type]) ?? 0;
  const running = (type && quota?.running[type]) ?? 0;
  const atLimit = limit > 0 && running >= limit;

  const blockedReason = (): string | null => {
    if (!type) return "Pick a Workload type.";
    if (atLimit) {
      return `${WORKLOAD_TYPE_LABEL[type]} limit reached (${running} of ${limit}). ` +
        "Hibernate or delete one first.";
    }
    if (isRepoApp && !containerId) {
      return `The ${repoSlug} Container is not installed on this platform.`;
    }
    if (!containerId) return "Pick a Container.";
    if (isApp && !subdomain.trim()) return "Applications need a subdomain.";
    if (isRepoApp) {
      if (preset !== "custom" && !entryFile.trim()) return "Pick the file to run.";
      if (!appCommand.trim()) return "Set the run command.";
      if (!Number.isInteger(appPort) || appPort < 1 || appPort > 65535) {
        return "App port must be between 1 and 65535.";
      }
    }
    if (!label.trim()) return "Name the Workload.";
    return null;
  };
  const blocked = blockedReason();

  const create = async () => {
    if (blocked || !type) return;
    setBusy(true); setError(null);
    try {
      const created = await provisionWorkload(owner, repo, {
        container_id: containerId, type, label: slugify(label),
        storage_gb: storageGb, cpus, memory_mb: memoryMb,
        ...(packageId ? { package_id: packageId } : {}),
        ...(isApp ? { subdomain: slugify(subdomain), access_tier: accessTier } : {}),
        ...(isRepoApp ? {
          app_command: appCommand.trim(), app_port: appPort,
          ...(appHealthPath.trim() ? { app_health_path: appHealthPath.trim() } : {}),
        } : {}),
        ...(isAgent ? {
          always_on: alwaysOn,
          ...(tokenQuota.trim() ? { token_quota_monthly: Number(tokenQuota) } : {}),
        } : {}),
      });
      setCreatedId(created.id);
      onProvisioned();
    } catch (e) {
      const m = (e as Error).message;
      setError(m); toast.error(m);
    } finally {
      setBusy(false);
    }
  };

  /** Enter run-from-repo mode with the current preset's defaults applied. */
  const chooseRepoSource = () => {
    const ap = findPreset(preset);
    setAppSource("repo");
    setAppPort(ap.defaultPort);
    setAppHealthPath(ap.healthPath ?? "");
    setAppCommandDirty(false);
    setAppCommand(buildAppCommand(ap, entryFile, ap.defaultPort));
    setStep("configure");
  };

  // Only what the user typed: picks and defaults are quick to redo.
  const dirty = !createdId && (label !== suggested || subdomain !== (prefill?.subdomain ?? "") ||
    tokenQuota !== "" || appCommandDirty);

  const title = createdId ? `Provisioning ${label}` : "New Workload";

  return (
    <Modal onClose={onClose} guard={dirty ? UNSAVED_CHANGES : null} className="max-w-2xl max-h-[88vh] flex flex-col">
      <div className="flex items-center gap-2 p-3 border-b">
        {!createdId && step !== "type" && (
          <button onClick={() => setStep(step === "configure" ? "container" : "type")}
            title="Back" className="p-1 rounded hover:bg-secondary">
            <ArrowLeft className="h-4 w-4" />
          </button>
        )}
        <Boxes className="h-4 w-4 text-primary" />
        <DialogTitle className="text-base leading-normal">{title}</DialogTitle>
        <span className="text-xs text-muted-foreground">{owner}/{repo}</span>
        <DialogClose className="ml-auto p-1 rounded hover:bg-secondary" aria-label="Close">
          <X className="h-4 w-4" />
        </DialogClose>
      </div>

      {createdId ? (
        <ProvisionProgress owner={owner} repo={repo} workloadId={createdId}
          onBackground={onClose}
          onDone={() => { onProvisioned(); onClose(); }} />
      ) : (
        <>
          <div className="flex-1 overflow-auto p-4">
            {error && (
              <div className="rounded-md border border-status-error/40 bg-status-error/5 px-3 py-2 text-sm text-status-error mb-3">
                {error}
              </div>
            )}

            {step === "type" && (
              <TypeStep selected={type} onSelect={(t) => {
                if (t === "model") { onModelType?.(); return; }
                setType(t); setStep("container");
              }} />
            )}

            {step === "container" && type && (
              <>
                {isApp && (
                  <SourceStep source={appSource}
                    onImage={() => setAppSource("image")}
                    onRepo={chooseRepoSource} />
                )}
                {(!isApp || appSource === "image") && (
                  <ContainerStep type={type} containers={forType} loading={containers === null}
                    status={containerStatus} selected={containerId}
                    onSelect={(id) => { setContainerId(id); setStep("configure"); }} />
                )}
              </>
            )}

            {step === "configure" && type && (
              <div className="space-y-4">
                {isRepoApp && (
                  <RepoAppConfig owner={owner} repo={repo}
                    preset={preset} setPreset={setPreset}
                    customRuntime={customRuntime} setCustomRuntime={setCustomRuntime}
                    entryFile={entryFile} setEntryFile={setEntryFile}
                    appPort={appPort} setAppPort={setAppPort}
                    command={appCommand} setCommand={setAppCommand}
                    commandDirty={appCommandDirty} setCommandDirty={setAppCommandDirty}
                    healthPath={appHealthPath} setHealthPath={setAppHealthPath} />
                )}
                <ConfigureStep
                  type={type} label={label} setLabel={setLabel}
                  cpus={cpus} setCpus={setCpus} memoryMb={memoryMb} setMemoryMb={setMemoryMb}
                  packages={packages} packageId={packageId} setPackageId={setPackageId}
                  storageGb={storageGb} setStorageGb={setStorageGb}
                  subdomain={subdomain} setSubdomain={setSubdomain}
                  accessTier={accessTier} setAccessTier={setAccessTier}
                  alwaysOn={alwaysOn} setAlwaysOn={setAlwaysOn}
                  tokenQuota={tokenQuota} setTokenQuota={setTokenQuota} />
              </div>
            )}
          </div>

          {/* Review strip — pinned, always visible, with the quota preflight. */}
          <div className="border-t p-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
            <span className="text-muted-foreground">
              {type ? WORKLOAD_TYPE_LABEL[type] : "Choose a type"}
            </span>
            <span className="text-muted-foreground">·</span>
            <span>
              {isRepoApp
                ? `${findPreset(preset).label}${entryFile ? ` · ${entryFile}` : ""}`
                : container?.name ?? "no Container"}
            </span>
            <span className="text-muted-foreground">·</span>
            <span className="text-muted-foreground">{cpus} vCPU · {Math.round(memoryMb / 1024)} GiB · {storageGb} GiB volume</span>
            {quota && limit > 0 && (
              <span className={`text-xs ${atLimit ? "text-status-error" : "text-muted-foreground"}`}>
                · {running} of {limit} running slots used
              </span>
            )}
            <div className="ml-auto flex items-center gap-2">
              {blocked && step === "configure" && (
                <span className="text-xs text-muted-foreground max-w-xs text-right">{blocked}</span>
              )}
              {step === "configure" ? (
                <button onClick={create} disabled={busy || !!blocked}
                  title={blocked ?? "Provision this Workload"}
                  className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90 disabled:opacity-50">
                  <Plus className="h-4 w-4" /> {busy ? "Creating…" : "Create"}
                </button>
              ) : (
                <button onClick={() => setStep(step === "type" ? "container" : "configure")}
                  disabled={(step === "type" && !type) || (step === "container" && !containerId)}
                  className="rounded-md border px-3 py-1.5 text-sm hover:bg-secondary disabled:opacity-50">
                  Next
                </button>
              )}
            </div>
          </div>
        </>
      )}
    </Modal>
  );
}

/** Step 1 — the three type cards, copy unchanged. */
function TypeStep({ selected, onSelect }:
  { selected: WorkloadType | null; onSelect: (t: WorkloadType) => void }) {
  return (
    <div className="space-y-2">
      <p className="text-sm text-muted-foreground">What kind of Workload?</p>
      {WORKLOAD_TYPES.map((t) => (
        <button key={t.id} type="button" disabled={!t.available}
          onClick={() => t.available && onSelect(t.id)}
          aria-pressed={selected === t.id}
          className={"w-full rounded-md border px-3 py-2 text-left transition " +
            (selected === t.id ? "border-primary bg-primary/10"
              : t.available ? "bg-background hover:bg-secondary"
              : "bg-background opacity-60 cursor-not-allowed")}>
          <span className="font-medium">{t.label}</span>
          <span className="block text-xs text-muted-foreground">{t.blurb}</span>
          {!t.available && (
            <span className="block text-xs text-muted-foreground mt-1">
              Not available yet.{" "}
              <a href="/docs/provision-a-container" className="text-primary hover:underline">
                What this type is for
              </a>
            </span>
          )}
        </button>
      ))}
    </div>
  );
}

/** Step 2 (Applications) — where the app comes from: an image or the repo. */
function SourceStep({ source, onImage, onRepo }:
  { source: "image" | "repo"; onImage: () => void; onRepo: () => void }) {
  return (
    <div className="space-y-2 mb-4">
      <p className="text-sm text-muted-foreground">
        Where does the app come from?{" "}
        <a href="/docs/create-an-application" target="_blank" rel="noreferrer"
          className="text-primary hover:underline">How-to</a>
      </p>
      <button type="button" onClick={onImage} aria-pressed={source === "image"}
        className={"w-full rounded-md border px-3 py-2 text-left transition " +
          (source === "image" ? "border-primary bg-primary/10" : "bg-background hover:bg-secondary")}>
        <span className="font-medium">Container image</span>
        <span className="block text-xs text-muted-foreground">
          Deploy a Container that already serves the app.
        </span>
      </button>
      <button type="button" onClick={onRepo} aria-pressed={source === "repo"}
        className={"w-full rounded-md border px-3 py-2 text-left transition " +
          (source === "repo" ? "border-primary bg-primary/10" : "bg-background hover:bg-secondary")}>
        <span className="font-medium">Run from repo</span>
        <span className="block text-xs text-muted-foreground">
          Run a script from this project&apos;s repo — Streamlit, Flask, Django, plain
          Python, Node.js, or a custom command. Dependencies install automatically.
        </span>
      </button>
    </div>
  );
}

/** Step 2 — Containers filtered to those declaring support for the type. */
function ContainerStep({ type, containers, loading, status, selected, onSelect }: {
  type: WorkloadType; containers: Container[]; loading: boolean;
  status: Record<string, string>; selected: string; onSelect: (id: string) => void;
}) {
  if (loading) return <p className="text-sm text-muted-foreground">Loading Containers…</p>;
  if (containers.length === 0) {
    return (
      <div className="rounded-md border border-dashed p-6 text-center">
        <p className="text-sm font-medium">
          No Containers support {WORKLOAD_TYPE_LABEL[type]} Workloads yet
        </p>
        <p className="text-sm text-muted-foreground mt-1">
          A Container is the image a Workload runs. Import or build one, and mark
          it as supporting this type.
        </p>
        <a href="/containers"
          className="inline-block mt-3 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium">
          Create a Container
        </a>
      </div>
    );
  }
  return (
    <div className="space-y-2">
      <p className="text-sm text-muted-foreground">Which Container should it run?</p>
      {containers.map((c) => {
        const s = status[c.id];
        return (
          <button key={c.id} type="button" onClick={() => onSelect(c.id)}
            aria-pressed={selected === c.id}
            className={"w-full flex items-center gap-2 rounded-md border px-3 py-2 text-left transition " +
              (selected === c.id ? "border-primary bg-primary/10" : "bg-background hover:bg-secondary")}>
            <span className="font-medium">{c.name}</span>
            <span className="text-xs text-muted-foreground font-mono truncate">{c.image}</span>
            {s && (
              <span className="ml-auto flex items-center gap-1 text-xs text-muted-foreground" title="Container status">
                <StatusDot status={s === "ready" ? "success" : s === "error" ? "error" : "warning"} />
                {s}
              </span>
            )}
            {selected === c.id && <Check className="h-4 w-4 text-primary shrink-0" />}
          </button>
        );
      })}
    </div>
  );
}

/** Step 3 — the existing size/package fields plus the type-specific ones. */
function ConfigureStep(p: {
  type: WorkloadType;
  label: string; setLabel: (v: string) => void;
  cpus: number; setCpus: (v: number) => void;
  memoryMb: number; setMemoryMb: (v: number) => void;
  packages: Package[]; packageId: string; setPackageId: (v: string) => void;
  storageGb: number; setStorageGb: (v: number) => void;
  subdomain: string; setSubdomain: (v: string) => void;
  accessTier: AccessTier; setAccessTier: (v: AccessTier) => void;
  alwaysOn: boolean; setAlwaysOn: (v: boolean) => void;
  tokenQuota: string; setTokenQuota: (v: string) => void;
}) {
  return (
    <div className="flex flex-wrap items-end gap-3">
      <label className="text-sm">
        <span className="block text-muted-foreground mb-1">Name</span>
        <input value={p.label} onChange={(e) => p.setLabel(e.target.value)} spellCheck={false}
          className="rounded-md border bg-background px-3 py-1.5 text-sm w-40 font-mono" />
      </label>
      <label className="text-sm">
        <span className="block text-muted-foreground mb-1">CPU (vCPU)</span>
        <select value={p.cpus} onChange={(e) => p.setCpus(Number(e.target.value))}
          className="rounded-md border bg-background px-3 py-1.5 text-sm w-24">
          {CPU_CHOICES.map((v) => <option key={v} value={v}>{v}</option>)}
        </select>
      </label>
      <label className="text-sm">
        <span className="block text-muted-foreground mb-1">RAM</span>
        <select value={p.memoryMb} onChange={(e) => p.setMemoryMb(Number(e.target.value))}
          className="rounded-md border bg-background px-3 py-1.5 text-sm w-28">
          {RAM_CHOICES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
      </label>
      <label className="text-sm">
        <span className="block text-muted-foreground mb-1">Packages</span>
        <select value={p.packageId} onChange={(e) => p.setPackageId(e.target.value)}
          className="rounded-md border bg-background px-3 py-1.5 text-sm w-36">
          <option value="">none</option>
          {p.packages.map((pkg) => <option key={pkg.id} value={pkg.id}>{pkg.name}</option>)}
        </select>
      </label>
      <label className="text-sm">
        <span className="block text-muted-foreground mb-1">Volume (GiB)</span>
        <input type="number" min={1} max={100} value={p.storageGb}
          onChange={(e) => p.setStorageGb(Number(e.target.value))}
          className="rounded-md border bg-background px-3 py-1.5 text-sm w-24" />
      </label>

      {p.type === "application" && (
        <>
          <label className="text-sm">
            <span className="block text-muted-foreground mb-1">Subdomain</span>
            <input value={p.subdomain} placeholder="myapp"
              onChange={(e) => p.setSubdomain(e.target.value)}
              className="rounded-md border bg-background px-3 py-1.5 text-sm w-36 font-mono" />
          </label>
          <label className="text-sm">
            <span className="block text-muted-foreground mb-1">Access</span>
            <select value={p.accessTier} onChange={(e) => p.setAccessTier(e.target.value as AccessTier)}
              className="rounded-md border bg-background px-3 py-1.5 text-sm w-40">
              <option value="private">Private (owner)</option>
              <option value="workspace">Workspace</option>
              <option value="authenticated">Authenticated</option>
              <option value="public">Public</option>
            </select>
          </label>
        </>
      )}

      {p.type === "agent" && (
        <>
          <label className="text-sm">
            <span className="block text-muted-foreground mb-1">Token quota / mo</span>
            <input type="number" min={0} value={p.tokenQuota} placeholder="off"
              onChange={(e) => p.setTokenQuota(e.target.value)}
              className="rounded-md border bg-background px-3 py-1.5 text-sm w-28" />
          </label>
          <label className="text-sm flex items-center gap-1.5 mt-5">
            <input type="checkbox" checked={p.alwaysOn}
              onChange={(e) => p.setAlwaysOn(e.target.checked)} />
            <span className="text-muted-foreground">Always-on</span>
          </label>
        </>
      )}
    </div>
  );
}
