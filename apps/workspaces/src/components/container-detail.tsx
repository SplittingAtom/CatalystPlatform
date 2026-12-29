"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  Boxes, FileCode2, GitFork, History, Hammer, Loader2, Power, RefreshCw,
  Save, Trash2, Undo2, X,
} from "lucide-react";
import { DialogClose, DialogTitle, Modal, UNSAVED_CHANGES, CodeEditor, StatusDot } from "@catalyst/ui";
import {
  deleteContainer, forkContainer, getBuildStatus, getContainerDockerfile,
  getContainerLogs, patchContainer, putContainerDockerfile,
  type RuntimeImage,
} from "@/lib/api";
import { ContainerVersionsTab } from "./container-versions-tab";

export type DetailTab = "overview" | "dockerfile" | "versions";

const BUILDING_STATES = ["pending", "building"];

/** Container detail modal: Overview / Dockerfile / Versions (WS spec bff58c60). */
export function ContainerDetail({ container, initialTab = "overview", onClose, onChanged, onForked }: {
  container: RuntimeImage;
  initialTab?: DetailTab;
  onClose: () => void;
  onChanged: () => void;
  onForked?: (fork: RuntimeImage) => void;
}) {
  const [rt, setRt] = useState<RuntimeImage>(container);
  const [tab, setTab] = useState<DetailTab>(initialTab);
  const [error, setError] = useState<string | null>(null);
  const [building, setBuilding] = useState(rt.status === "building");
  const [dirty, setDirty] = useState(false);

  // Poll the latest build while one is running so the whole dialog (all
  // tabs) knows when Build actions may re-enable.
  useEffect(() => {
    if (!building) return;
    const id = setInterval(() => {
      getBuildStatus(rt.id).then((b) => {
        if (!BUILDING_STATES.includes(b.status ?? "")) {
          setBuilding(false);
          onChanged();
        }
      }).catch(() => {});
    }, 4000);
    return () => clearInterval(id);
  }, [building, rt.id, onChanged]);

  const startedBuild = useCallback(() => {
    setBuilding(true);
    setRt((r) => ({ ...r, status: "building" }));
    onChanged();
  }, [onChanged]);

  const applyUpdated = useCallback((updated: RuntimeImage) => {
    setRt(updated);
    onChanged();
  }, [onChanged]);

  return (
    <Modal onClose={onClose} guard={dirty ? UNSAVED_CHANGES : null} className="max-w-3xl max-h-[92vh] flex flex-col">
      <div className="flex items-center gap-2 p-3 border-b">
        <Boxes className="h-4 w-4 text-primary" />
        <DialogTitle className="text-base leading-normal">{rt.name}</DialogTitle>
        <span className="text-xs text-muted-foreground font-mono">{rt.slug}</span>
        {building && (
          <span className="inline-flex items-center gap-1 text-xs text-status-warning">
            <Loader2 className="h-3 w-3 animate-spin" /> building
          </span>
        )}
        <DialogClose className="ml-auto p-1 rounded hover:bg-secondary" aria-label="Close">
          <X className="h-4 w-4" />
        </DialogClose>
      </div>

      <div className="flex gap-1 px-3 pt-2 border-b">
        {([
          ["overview", "Overview", Boxes],
          ["dockerfile", "Dockerfile", FileCode2],
          ["versions", "Versions", History],
        ] as const).map(([key, label, Icon]) => (
          <button key={key} onClick={() => setTab(key)}
            className={`inline-flex items-center gap-1.5 px-3 py-1.5 text-sm rounded-t-md border border-b-0 ${
              tab === key ? "bg-card font-medium" : "bg-muted text-muted-foreground hover:text-foreground"
            }`}>
            <Icon className="h-3.5 w-3.5" /> {label}
            {key === "versions" && (rt.version_count ?? 0) > 0 && (
              <span className="text-[10px] rounded-full border px-1.5">{rt.version_count}</span>
            )}
          </button>
        ))}
      </div>

      <div className="flex-1 overflow-auto p-4">
        {error && <p className="text-sm text-status-error mb-3">{error}</p>}
        {tab === "overview" && (
          <OverviewTab rt={rt} onError={setError} onUpdated={applyUpdated}
            onDeleted={() => { onChanged(); onClose(); }} onForked={onForked} />
        )}
        {tab === "dockerfile" && (
          <DockerfileTab rt={rt} building={building} onError={setError}
            onBuildStarted={startedBuild} onSaved={applyUpdated} onDirtyChange={setDirty} />
        )}
        {tab === "versions" && (
          <ContainerVersionsTab rt={rt} building={building} onError={setError}
            onRuntimeUpdated={applyUpdated} onBuildStarted={startedBuild} />
        )}
      </div>
    </Modal>
  );
}

function OverviewTab({ rt, onError, onUpdated, onDeleted, onForked }: {
  rt: RuntimeImage;
  onError: (e: string | null) => void;
  onUpdated: (r: RuntimeImage) => void;
  onDeleted: () => void;
  onForked?: (fork: RuntimeImage) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [forkName, setForkName] = useState<string | null>(null);
  const disabled = rt.status === "disabled";

  const toggleStatus = async () => {
    setBusy(true); onError(null);
    try {
      const updated = await patchContainer(rt.id, { status: disabled ? "ready" : "disabled" });
      onUpdated(updated);
    } catch (e) { onError((e as Error).message); }
    setBusy(false);
  };

  const doDelete = async () => {
    setBusy(true); onError(null);
    try {
      await deleteContainer(rt.id);
      onDeleted();
    } catch (e) { onError((e as Error).message); setBusy(false); }
  };

  const doFork = async () => {
    if (forkName == null || !forkName.trim()) { onError("Fork name is required"); return; }
    setBusy(true); onError(null);
    try {
      const fork = await forkContainer(rt.id, { name: forkName.trim() });
      setForkName(null);
      onForked?.(fork);
    } catch (e) { onError((e as Error).message); }
    setBusy(false);
  };

  const facts: [string, React.ReactNode][] = [
    ["Image", <span key="i" className="font-mono text-xs break-all">{rt.image}</span>],
    ["Active version", rt.active_version_number != null ? `v${rt.active_version_number}` : "—"],
    ["Versions", String(rt.version_count ?? 0)],
    ["App port", String(rt.app_port ?? "—")],
    ["Source", rt.source_type ?? "—"],
    ["Types", (rt.supported_types ?? ["development"]).join(", ")],
    ["Status", (
      <span key="s" className="inline-flex items-center gap-1.5">
        <StatusDot status={rt.status === "ready" ? "success" : rt.status === "failed" ? "error" : "warning"} />
        {rt.status}
      </span>
    )],
  ];

  return (
    <div className="space-y-4">
      {rt.description && <p className="text-sm text-muted-foreground">{rt.description}</p>}
      <dl className="grid grid-cols-[8rem_1fr] gap-y-2 text-sm">
        {facts.map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="text-muted-foreground">{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      <div className="flex gap-2 pt-2 border-t">
        <button onClick={toggleStatus} disabled={busy}
          className="inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm hover:bg-secondary disabled:opacity-50">
          <Power className="h-4 w-4" /> {disabled ? "Enable" : "Disable"}
        </button>
        {forkName != null ? (
          <span className="inline-flex items-center gap-2 text-sm">
            <input value={forkName} onChange={(e) => setForkName(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter") doFork(); if (e.key === "Escape") { e.preventDefault(); setForkName(null); } }}
              autoFocus placeholder="New container name"
              aria-label="Fork name"
              className="w-56 rounded-md border bg-background px-2 py-1.5 text-sm" />
            <button onClick={doFork} disabled={busy || !forkName.trim()}
              className="rounded-md bg-primary text-primary-foreground px-2 py-1 text-xs font-medium disabled:opacity-50">
              {busy ? "Forking…" : "Create fork"}
            </button>
            <button onClick={() => setForkName(null)} disabled={busy}
              className="rounded-md border px-2 py-1 text-xs">
              Cancel
            </button>
          </span>
        ) : (
          <button onClick={() => setForkName(`${rt.name} (fork)`)} disabled={busy}
            title="Copy this Container's Dockerfile and settings into a new, independent Container"
            className="inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm hover:bg-secondary disabled:opacity-50">
            <GitFork className="h-4 w-4" /> Fork
          </button>
        )}
        {rt.source_type !== "builtin" && (
          confirmDelete ? (
            <span className="inline-flex items-center gap-2 text-sm">
              Delete this container?
              <button onClick={doDelete} disabled={busy}
                className="rounded-md bg-status-error text-white px-2 py-1 text-xs font-medium disabled:opacity-50">
                Delete
              </button>
              <button onClick={() => setConfirmDelete(false)} className="rounded-md border px-2 py-1 text-xs">
                Cancel
              </button>
            </span>
          ) : (
            <button onClick={() => setConfirmDelete(true)} disabled={busy}
              className="inline-flex items-center gap-1.5 rounded-md border border-status-error/40 text-status-error px-3 py-1.5 text-sm hover:bg-status-error/10 disabled:opacity-50">
              <Trash2 className="h-4 w-4" /> Delete
            </button>
          )
        )}
      </div>
      {disabled && (
        <p className="text-xs text-muted-foreground">
          Disabled containers stay listed here but are hidden from provisioning pickers.
        </p>
      )}
    </div>
  );
}

function DockerfileTab({ rt, building, onError, onBuildStarted, onSaved, onDirtyChange }: {
  rt: RuntimeImage;
  building: boolean;
  onError: (e: string | null) => void;
  onBuildStarted: () => void;
  onSaved: (r: RuntimeImage) => void;
  /** Tells the modal whether closing would lose edits. */
  onDirtyChange: (dirty: boolean) => void;
}) {
  const [dockerfile, setDockerfile] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [logs, setLogs] = useState<string | null>(null);
  const original = useRef<string>("");

  useEffect(() => {
    getContainerDockerfile(rt.id)
      .then(({ dockerfile: df }) => { original.current = df; setDockerfile(df); })
      .catch((e) => onError((e as Error).message));
  }, [rt.id, onError]);

  // Tail logs while a build runs (and once after it finishes).
  useEffect(() => {
    if (!building) return;
    const fetchLogs = () =>
      getContainerLogs(rt.id).then((l) => setLogs(l.logs)).catch(() => {});
    fetchLogs();
    const id = setInterval(fetchLogs, 4000);
    return () => { clearInterval(id); fetchLogs(); };
  }, [building, rt.id]);

  const save = async (rebuild: boolean) => {
    if (dockerfile == null) return;
    setBusy(true); onError(null);
    try {
      const updated = await putContainerDockerfile(rt.id, {
        dockerfile, rebuild, ...(note.trim() ? { note: note.trim() } : {}),
      });
      original.current = dockerfile;
      setNote("");
      onSaved(updated);
      if (rebuild) onBuildStarted();
    } catch (e) { onError((e as Error).message); }
    setBusy(false);
  };

  const dirty = dockerfile != null && (dockerfile !== original.current || note !== "");
  useEffect(() => {
    onDirtyChange(dirty);
    return () => onDirtyChange(false);
  }, [dirty, onDirtyChange]);

  if (dockerfile == null) {
    return <p className="text-sm text-muted-foreground">Loading Dockerfile…</p>;
  }

  const edited = dockerfile !== original.current;

  return (
    <div className="space-y-3">
      <CodeEditor value={dockerfile} onChange={setDockerfile} language="dockerfile"
        height="20rem" aria-label="Dockerfile" placeholder="FROM …" />
      <div className="flex items-center gap-2">
        <input value={note} onChange={(e) => setNote(e.target.value)}
          placeholder="Version note (optional)"
          className="flex-1 rounded-md border bg-background px-2 py-1.5 text-sm" />
        <button onClick={() => { setDockerfile(original.current); }} disabled={!edited || busy}
          className="inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm hover:bg-secondary disabled:opacity-50">
          <Undo2 className="h-4 w-4" /> Revert
        </button>
        <button onClick={() => save(false)} disabled={!edited || busy || building}
          className="inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm hover:bg-secondary disabled:opacity-50">
          <Save className="h-4 w-4" /> Save only
        </button>
        <button onClick={() => save(true)} disabled={busy || building}
          title={building ? "A build is already running for this container" : undefined}
          className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90 disabled:opacity-50">
          {building ? <RefreshCw className="h-4 w-4 animate-spin" /> : <Hammer className="h-4 w-4" />}
          {building ? "Building…" : "Save & Build new version"}
        </button>
      </div>
      {logs != null && (
        <pre className="max-h-48 overflow-auto rounded-md border bg-background p-2 text-xs font-mono whitespace-pre-wrap">
          {logs || "Waiting for build logs…"}
        </pre>
      )}
    </div>
  );
}
