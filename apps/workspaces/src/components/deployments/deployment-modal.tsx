"use client";

import { useCallback, useEffect, useState, type ReactNode } from "react";
import { X } from "lucide-react";
import { DialogClose, DialogTitle, Modal, StatusDot, useConfirm, usePrompt, useToast } from "@catalyst/ui";
import {
  deleteDeployment, getDeploymentHistory, getRuntimeDeploys, getRuntimeHealth, rollbackDeployment,
  rollbackRuntime, setDeploymentAccess, setRuntimeAccess, stopRuntime, transferDeployment,
  wlDelete, wlResume,
  type AccessTier, type DeploymentRow, type RuntimeHealth,
} from "@/lib/api";
import {
  accessChoices, accessLabel, applicationDeploys, callersOf, can, healthOf, lossOf, modelDeploys, rollbackTarget,
  resourcesLabel, urlOf, useLabel, type DeployEntry,
} from "@/lib/deployments";
import { transferApplication } from "@/lib/transfer";
import { usePolling } from "@/lib/use-polling";
import { DeployEntries } from "./deploy-entries";

const BUTTON = "rounded-md border px-2.5 py-1 text-xs hover:bg-secondary disabled:opacity-50";
const DANGER = "rounded-md border border-status-error/50 px-2.5 py-1 text-xs text-status-error "
  + "hover:bg-status-error/10 disabled:opacity-50";

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="break-words">{children}</dd>
    </div>
  );
}

const reason = (e: unknown) => (e as Error).message || "The request failed";

/** One deployment: its facts, its deploys, and the actions the server says this
 * person may take. The server checks each of them again. */
export function DeploymentModal({ row, rows, onClose, onChanged }: {
  row: DeploymentRow; rows: DeploymentRow[]; onClose: () => void; onChanged: () => void;
}) {
  const isApp = row.kind === "application";
  const ws = row.workspace ?? "";
  const proj = row.project ?? "";
  const slug = row.slug ?? "";
  const [entries, setEntries] = useState<DeployEntry[] | null>(null);
  const [previous, setPrevious] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [live, setLive] = useState<RuntimeHealth | null>(null);
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const confirm = useConfirm();
  const prompt = usePrompt();

  const load = useCallback(async () => {
    try {
      if (isApp) {
        const d = await getRuntimeDeploys(row.id);
        setEntries(applicationDeploys(d, row.created_at));
        setPrevious(rollbackTarget(d));
      } else {
        const { history } = await getDeploymentHistory(ws, proj, slug);
        setEntries(modelDeploys(history));
        const other = history.find((h) => h.status === "succeeded" && h.version != null
          && h.version !== row.version);
        setPrevious(other ? `v${other.version}` : null);
      }
      setError(null);
    } catch (e) { setError(reason(e)); }
  }, [isApp, row.id, row.created_at, row.version, ws, proj, slug]);
  usePolling(load, 10000);
  useEffect(() => {
    if (isApp) getRuntimeHealth(row.id).then(setLive).catch(() => setLive(null));
  }, [isApp, row.id, row.status]);

  const run = async (work: () => Promise<unknown>, done: string, close = false) => {
    setBusy(true);
    try {
      await work();
      toast.success(done);
      onChanged();
      if (close) onClose(); else void load();
    } catch (e) { toast.error(reason(e)); }
    finally { setBusy(false); }
  };

  const stop = async () => {
    if (await confirm({
      title: `Stop "${row.name}"?`,
      description: "Its address stops working until its owner starts it again. Its volume is kept.",
      confirmLabel: "Stop application", destructive: true,
    })) await run(() => stopRuntime(row.id), "Application stopped");
  };
  const rollBack = async () => {
    if (await confirm({
      title: `Roll back "${row.name}" to ${previous}?`,
      description: isApp ? "The application restarts with the code of that commit."
        : "The endpoint serves the previous version again.",
      confirmLabel: "Roll back",
    })) await run(() => (isApp ? rollbackRuntime(row.id, previous ?? undefined) : rollbackDeployment(ws, proj, slug)),
      "Rollback started");
  };
  const transfer = async () => {
    const email = await prompt({
      title: `Transfer "${row.name}"`,
      description: isApp
        ? "The application is stopped and the current owner's credentials are revoked. The new owner "
          + "has to start it; from then on it works with their data permissions."
        : "The model keeps serving and its keys stay valid. The new owner manages it from now on.",
      label: "Email of the new owner", hint: "A member of the same Workspace.",
      confirmLabel: "Transfer",
      validate: (v) => (v.includes("@") ? null : "Enter an email address"),
    });
    if (email) {
      // A private deployment may be out of this person's sight afterwards.
      if (isApp) toast.toast("Transfer started. Stopping the application can take a few minutes.");
      await run(() => (isApp ? transferApplication(row.id, email)
        : transferDeployment(ws, proj, slug, email)), `Transferred to ${email}`, true);
    }
  };
  const share = async (access: AccessTier) => {
    if (await confirm({
      title: `Change who can use "${row.name}"?`,
      description: `From "${accessLabel(row.access)}" to "${accessLabel(access)}".`
        + (access === "public" ? " Anyone on the network can open it without signing in." : ""),
      confirmLabel: "Change access",
    })) await run(() => (isApp ? setRuntimeAccess(row.id, access)
      : setDeploymentAccess(ws, proj, slug, access)), "Access changed");
  };
  const remove = async () => {
    if (await confirm({
      title: `Delete the ${isApp ? "application" : "deployment of"} "${row.name}"?`,
      description: lossOf(row, rows),
      confirmLabel: isApp ? "Delete application" : "Delete deployment", destructive: true,
    })) await run(() => (isApp ? wlDelete(row.id) : deleteDeployment(ws, proj, slug)),
      isApp ? "Application deleted" : "Deployment deletion started", true);
  };

  const health = healthOf(row);
  const url = urlOf(row);
  const choices = can(row, "access") ? accessChoices(row) : [];
  const running = isApp && !["stopped", "stopping", "terminating"].includes(row.status);
  const callers = callersOf(row, rows);

  return (
    <Modal onClose={onClose} className="max-w-2xl max-h-[85vh] overflow-auto">
      <div className="flex items-center gap-2 border-b p-3">
        <DialogTitle className="min-w-0 truncate text-base leading-normal">{row.name}</DialogTitle>
        <span className="text-xs text-muted-foreground">{isApp ? "Application" : "Model"}</span>
        <DialogClose className="ml-auto rounded p-1 hover:bg-secondary" aria-label="Close">
          <X className="h-4 w-4" />
        </DialogClose>
      </div>
      <div className="space-y-4 p-4 text-sm">
        <dl className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Fact label="Health">
            <span className="flex items-center gap-1.5">
              <StatusDot status={health.tone} pulse={health.pulse} /> {health.label}
              {live && live.restart_count > 0 && ` · ${live.restart_count} restarts`}
            </span>
            {(live?.crash_reason || health.detail) && (
              <span className="text-xs text-muted-foreground">{live?.crash_reason || health.detail}</span>
            )}
          </Fact>
          <Fact label="URL">
            {url ? (isApp
              ? <a href={url} target="_blank" rel="noreferrer" className="break-all font-mono text-xs text-primary hover:underline">{url}</a>
              : <span className="break-all font-mono text-xs">{url}</span>) : "none"}
          </Fact>
          <Fact label="Who can use it">
            {choices.length > 0 ? (
              <select value={row.access} disabled={busy} aria-label="Who can use it"
                onChange={(e) => void share(e.target.value as AccessTier)}
                className="rounded-md border bg-background px-2 py-1 text-xs">
                {choices.map((c) => <option key={c} value={c}>{accessLabel(c)}</option>)}
              </select>
            ) : accessLabel(row.access)}
          </Fact>
          <Fact label="Owner">{row.owner_name ?? "unknown"}{row.mine ? " (you)" : ""}</Fact>
          <Fact label="Resources">{resourcesLabel(row)}</Fact>
          <Fact label="Use">{useLabel(row)}</Fact>
          <Fact label="Project">
            {ws && proj ? <a className="text-primary hover:underline"
              href={isApp ? `/projects/${ws}/${proj}` : `/projects/${ws}/${proj}/models/${slug}`}>
              {ws}/{proj}</a> : ws || "none"}
          </Fact>
          <Fact label={isApp ? "Models it calls" : "Applications that call it"}>
            {(isApp ? (row.calls ?? []).map((c) => c.name) : callers.map((c) => c.name)).join(", ")
              || "None that you can see"}
          </Fact>
        </dl>

        <div className="rounded-md border p-3">
          <span className="font-medium">Deploys</span>
          {error ? <p role="alert" className="mt-2 text-xs text-status-error">{error}</p>
            : entries ? <DeployEntries entries={entries} />
              : <p className="mt-2 text-xs text-muted-foreground">Loading deploys…</p>}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {isApp && can(row, "start") && row.status === "stopped" && (
            <button type="button" className={BUTTON} disabled={busy}
              onClick={() => void run(() => wlResume(row.id), "Application starting")}>Start</button>
          )}
          {running && can(row, "stop") && (
            <button type="button" className={BUTTON} disabled={busy} onClick={() => void stop()}>Stop</button>
          )}
          {can(row, "rollback") && previous && (
            <button type="button" className={BUTTON} disabled={busy} onClick={() => void rollBack()}>
              Roll back to {previous}
            </button>
          )}
          {can(row, "transfer") && (
            <button type="button" className={BUTTON} disabled={busy || row.locked}
              onClick={() => void transfer()}>Transfer</button>
          )}
          {can(row, "delete") && (
            <button type="button" className={DANGER} disabled={busy || row.locked}
              onClick={() => void remove()}>Delete</button>
          )}
          {row.locked && <span className="text-xs text-muted-foreground">Locked: unlock it to transfer or delete it.</span>}
        </div>
      </div>
    </Modal>
  );
}
