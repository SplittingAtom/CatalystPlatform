"use client";

/** Every application and deployed model the caller may see, in one list (CAT-400). */

import { useCallback, useMemo, useState } from "react";
import { DataTable, EmptyState, PageHeader, StatusDot, type DataTableColumn } from "@catalyst/ui";
import { AppNav } from "@/components/app-nav";
import { DeploymentModal } from "@/components/deployments/deployment-modal";
import { listDeployments, type DeploymentRow, type DeploymentsList } from "@/lib/api";
import {
  accessLabel, filterRows, healthOf, NOT_RECORDED, resourcesLabel, unknownPrivate, urlOf, useLabel,
  type KindFilter,
} from "@/lib/deployments";
import { SessionError } from "@/lib/session";
import { usePolling } from "@/lib/use-polling";

const FIELD = "rounded-md border bg-background px-3 py-2 text-sm";
const KIND_LABEL: Record<KindFilter, string> = {
  all: "Applications and models", application: "Applications", model: "Models",
};
const keyOf = (r: DeploymentRow) => `${r.kind}:${r.id}`;

function columns(open: (row: DeploymentRow) => void): DataTableColumn<DeploymentRow>[] {
  return [
    { key: "name", header: "Name", cell: (r) => (
      <div className="min-w-36">
        <button type="button" onClick={(e) => { e.stopPropagation(); open(r); }}
          className="text-left font-medium hover:underline">{r.name}</button>
        <div className="text-xs text-muted-foreground">
          {r.kind === "application" ? "Application" : "Model"}
          {r.workspace && ` · ${r.workspace}${r.project ? `/${r.project}` : ""}`}
        </div>
      </div>) },
    { key: "health", header: "Health", cell: (r) => {
      const h = healthOf(r);
      return <span className="flex items-center gap-1.5 whitespace-nowrap" title={h.detail || undefined}>
        <StatusDot status={h.tone} pulse={h.pulse} />{h.label}</span>;
    } },
    { key: "url", header: "URL", cell: (r) => {
      const url = urlOf(r);
      if (!url) return <span className="text-muted-foreground">none</span>;
      const text = <span className="block max-w-56 truncate font-mono text-xs" title={url}>{url.replace("https://", "")}</span>;
      return r.kind === "application"
        ? <a href={url} target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()}
            className="text-primary hover:underline">{text}</a>
        : text;
    } },
    { key: "access", header: "Who can use it", cell: (r) => accessLabel(r.access) },
    { key: "owner", header: "Owner", cell: (r) => `${r.owner_name ?? "unknown"}${r.mine ? " (you)" : ""}` },
    { key: "resources", header: "Resources", cell: (r) => <span className="text-xs">{resourcesLabel(r)}</span> },
    { key: "commit", header: "Commit", cell: (r) => (
      <div className="whitespace-nowrap">
        <span className={r.commit ? "font-mono text-xs" : "text-xs text-muted-foreground"}>
          {r.commit ? r.commit.slice(0, 10) : NOT_RECORDED}</span>
        {r.version != null && <span className="text-xs text-muted-foreground"> v{r.version}</span>}
        {r.last_deploy?.by && <div className="text-xs text-muted-foreground">by {r.last_deploy.by}</div>}
      </div>) },
    { key: "calls", header: "Models it calls", cell: (r) => (r.kind === "model" ? ""
      : r.calls?.length ? r.calls.map((c) => c.name).join(", ")
        : <span className="text-xs text-muted-foreground">None seen</span>) },
    { key: "use", header: "Use", cell: (r) => <span className="text-xs">{useLabel(r)}</span> },
  ];
}

export default function DeploymentsPage() {
  const [data, setData] = useState<DeploymentsList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [kind, setKind] = useState<KindFilter>("all");
  const [query, setQuery] = useState("");
  const [unusedPrivate, setUnusedPrivate] = useState(false);
  const [openKey, setOpenKey] = useState<string | null>(null);

  const load = useCallback(async () => {
    try { setData(await listDeployments()); setError(null); }
    catch (e) {
      setError(e instanceof SessionError ? "Your session expired — sign in again."
        : (e as Error).message || "Could not load deployments.");
    }
  }, []);
  usePolling(load, 15000);

  const rows = useMemo(() => data?.deployments ?? [], [data]);
  const shown = useMemo(() => filterRows(rows, { kind, query, unusedPrivate }),
    [rows, kind, query, unusedPrivate]);
  const cols = useMemo(() => columns((r) => setOpenKey(keyOf(r))), []);
  const open = rows.find((r) => keyOf(r) === openKey);
  const unknown = unknownPrivate(rows);

  return (
    <AppNav active="deployments" wide>
      <PageHeader title="Deployments"
        description="Every application and deployed model you can see. Nothing here is deleted automatically." />
      <div className="flex flex-wrap items-center gap-3">
        <input value={query} onChange={(e) => setQuery(e.target.value)} className={`w-64 ${FIELD}`}
          placeholder="Search deployments…" aria-label="Search deployments" />
        <select value={kind} onChange={(e) => setKind(e.target.value as KindFilter)} className={FIELD}
          aria-label="Type">
          {(Object.keys(KIND_LABEL) as KindFilter[]).map((k) => <option key={k} value={k}>{KIND_LABEL[k]}</option>)}
        </select>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={unusedPrivate} onChange={(e) => setUnusedPrivate(e.target.checked)} />
          Private, unused for 30 days
        </label>
        {data && <span className="ml-auto text-sm text-muted-foreground">{shown.length} shown</span>}
      </div>

      {unusedPrivate && (
        <p className="text-sm text-muted-foreground">
          Open one to delete it. An application counts as used when its owner opens its address, a
          model when it is called; background work is not seen.
          {unknown > 0 && ` For ${unknown} private deployment${unknown === 1 ? "" : "s"} the use is unknown, `
            + "because it has not been recorded for 30 days yet; they are not in this list."}
        </p>
      )}
      {error && <p role="alert" className="text-sm text-status-error">{error}</p>}
      {data && data.unavailable.length > 0 && (
        <p role="alert" className="text-sm text-status-warning">
          The list is incomplete: {data.unavailable.join(" and ")} could not be loaded.
        </p>
      )}
      {!data && !error && <p className="text-sm text-muted-foreground">Loading deployments…</p>}
      {data && (
        <DataTable columns={cols} rows={shown} rowKey={keyOf} onRowClick={(r) => setOpenKey(keyOf(r))}
          empty={<EmptyState title={rows.length ? "No matches" : "No deployments yet"}
            description={rows.length ? "No deployment you can see fits these filters."
              : "Deploy an application or a model from a Project and it will appear here."} />} />
      )}
      {data && (
        <p className="text-xs text-muted-foreground">
          {data.calls_known_since
            ? `Which application calls which model is recorded since ${data.calls_known_since.slice(0, 10)}, `
              + "from calls made with the application's own serving token."
            : "Which application calls which model is not being recorded at the moment."}
        </p>
      )}
      {open && <DeploymentModal key={keyOf(open)} row={open} rows={rows}
        onClose={() => setOpenKey(null)} onChanged={() => void load()} />}
    </AppNav>
  );
}
