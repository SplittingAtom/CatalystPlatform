"use client";

import { useCallback, useEffect, useState } from "react";
import { Boxes, Download, Hammer, Pencil, X, RefreshCw } from "lucide-react";
import {
  Card, CardContent, CodeEditor, DialogClose, DialogTitle, Modal, UNSAVED_CHANGES, StatusDot,
} from "@catalyst/ui";
import { SettingsShell } from "@/components/settings-nav";
import { SettingsBackLink } from "@/components/settings-back-link";
import { ContainerDetail, type DetailTab } from "@/components/container-detail";
import {
  buildContainer, getAdminContainers, getBuildStatus, importContainer,
  type RuntimeImage, type RuntimeType,
} from "@/lib/api";
import { WORKLOAD_TYPES } from "@/lib/workload";

const DEFAULT_DOCKERFILE =
  "FROM jupyter/base-notebook:latest\n# Add packages, then the runtime must serve on the app port.\nRUN pip install --no-cache-dir pandas numpy\n";

type TypeTab = "all" | RuntimeType;

/** A Container belongs to a type tab when it can be provisioned as that type. */
const supportsType = (c: RuntimeImage, t: RuntimeType) =>
  (c.supported_types ?? ["development"]).includes(t);

export default function ContainersPage() {
  const [rows, setRows] = useState<RuntimeImage[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [mode, setMode] = useState<null | "import" | "build">(null);
  const [tab, setTab] = useState<TypeTab>("all");
  const [detail, setDetail] = useState<{ container: RuntimeImage; tab: DetailTab } | null>(null);

  const load = useCallback(() => {
    getAdminContainers().then(setRows).catch((e) => setError((e as Error).message));
  }, []);
  useEffect(load, [load]);

  return (
    <SettingsShell active="containers">
      <SettingsBackLink />
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold flex items-center gap-2">
          <Boxes className="h-6 w-6 text-primary" /> Containers
        </h1>
        <div className="flex gap-2">
          <button onClick={() => setMode("import")}
            className="inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm hover:bg-secondary">
            <Download className="h-4 w-4" /> Import image
          </button>
          <button onClick={() => setMode("build")}
            className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90">
            <Hammer className="h-4 w-4" /> Build from Dockerfile
          </button>
        </div>
      </div>

      {error && <p className="text-sm text-status-error">{error}</p>}

      {/* Workload-type tabs — a Container appears wherever it can be provisioned. */}
      <div className="flex items-center gap-1 border-b">
        {([{ id: "all" as TypeTab, label: "All" },
          ...WORKLOAD_TYPES.map((t) => ({ id: t.id as TypeTab, label: t.label }))]).map((t) => {
          const count = t.id === "all" ? (rows?.length ?? 0)
            : (rows?.filter((c) => supportsType(c, t.id as RuntimeType)).length ?? 0);
          return (
            <button key={t.id} onClick={() => setTab(t.id)}
              aria-current={tab === t.id ? "page" : undefined}
              className={`px-3 py-2 text-sm font-medium border-b-2 transition-colors ${
                tab === t.id ? "border-primary text-primary" : "border-transparent text-muted-foreground hover:text-foreground"
              }`}>
              {t.label}
              <span className="ml-1.5 text-xs text-muted-foreground">{count}</span>
            </button>
          );
        })}
      </div>

      <Card>
        <CardContent>
          {rows === null ? (
            <p className="text-sm text-muted-foreground">Loading…</p>
          ) : rows.length === 0 ? (
            <p className="text-sm text-muted-foreground">No containers yet — import or build one.</p>
          ) : (
            <ul className="divide-y">
              {(tab === "all" ? rows : rows.filter((c) => supportsType(c, tab))).map((c) => (
                <li key={c.id}
                  onClick={() => setDetail({ container: c, tab: "overview" })}
                  className="flex items-center gap-3 py-2 text-sm cursor-pointer hover:bg-secondary/40 rounded px-1 -mx-1">
                  <StatusDot status={c.status === "ready" ? "success" : c.status === "failed" ? "error" : "warning"} />
                  <span className="font-medium">{c.name}</span>
                  <span className="text-xs text-muted-foreground">{c.status}</span>
                  {c.active_version_number != null && (
                    <span className="text-[11px] font-mono rounded-full border px-1.5 py-0.5 text-muted-foreground"
                      title="Active version · total versions">
                      v{c.active_version_number} · {c.version_count ?? 1}
                    </span>
                  )}
                  <span className="flex items-center gap-1" title="Runtime types this Container can be provisioned as">
                    {(c.supported_types ?? ["development"]).map((t) => (
                      <span key={t}
                        className="text-[10px] uppercase tracking-wide rounded-full border px-1.5 py-0.5 text-muted-foreground">
                        {t}
                      </span>
                    ))}
                  </span>
                  <span className="ml-auto text-xs font-mono text-muted-foreground truncate max-w-md">{c.image}</span>
                  <button
                    onClick={(e) => { e.stopPropagation(); setDetail({ container: c, tab: "dockerfile" }); }}
                    title="Edit Dockerfile & build a new version"
                    aria-label={`Edit Dockerfile for ${c.name}`}
                    className="p-1.5 rounded hover:bg-secondary text-muted-foreground hover:text-foreground">
                    <Pencil className="h-4 w-4" />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </CardContent>
      </Card>

      {mode && (
        <ContainerDialog mode={mode} onClose={() => setMode(null)} onDone={() => { setMode(null); load(); }} />
      )}
      {detail && (
        <ContainerDetail container={detail.container} initialTab={detail.tab}
          onClose={() => setDetail(null)} onChanged={load}
          onForked={(fork) => { setDetail({ container: fork, tab: "overview" }); load(); }} />
      )}
    </SettingsShell>
  );
}

function ContainerDialog({ mode, onClose, onDone }:
  { mode: "import" | "build"; onClose: () => void; onDone: () => void }) {
  const [name, setName] = useState("");
  const [sourceImage, setSourceImage] = useState("");
  const [dockerfile, setDockerfile] = useState(DEFAULT_DOCKERFILE);
  const [appPort, setAppPort] = useState(8888);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [buildId, setBuildId] = useState<string | null>(null);
  const [status, setStatus] = useState<string>("");

  const dirty = !buildId &&
    (name !== "" || sourceImage !== "" || dockerfile !== DEFAULT_DOCKERFILE);

  // Poll build status once a build starts.
  useEffect(() => {
    if (!buildId) return;
    const id = setInterval(() => {
      getBuildStatus(buildId).then((b) => {
        setStatus(b.status || "building");
        const done = ["complete", "succeeded", "success"];
        if (done.includes(b.status || "") || b.status === "failed") {
          clearInterval(id);
          if (b.status === "failed") setError("Build failed. Check the Dockerfile.");
          else onDone();
        }
      }).catch(() => {});
    }, 4000);
    return () => clearInterval(id);
  }, [buildId, onDone]);

  const submit = async () => {
    if (!name.trim()) { setError("Name is required"); return; }
    setBusy(true); setError(null);
    try {
      if (mode === "import") {
        if (!sourceImage.trim()) { setError("Source image is required"); setBusy(false); return; }
        await importContainer({ name: name.trim(), source_image: sourceImage.trim(), app_port: appPort });
        onDone();
      } else {
        const c = await buildContainer({ name: name.trim(), dockerfile, app_port: appPort });
        setBuildId(c.id); setStatus("building");
      }
    } catch (e) { setError((e as Error).message); setBusy(false); }
  };

  return (
    <Modal onClose={onClose} guard={dirty ? UNSAVED_CHANGES : null} className="max-w-2xl max-h-[90vh] flex flex-col">
      <div className="flex items-center gap-2 p-3 border-b">
        {mode === "import" ? <Download className="h-4 w-4 text-primary" /> : <Hammer className="h-4 w-4 text-primary" />}
        <DialogTitle className="text-base leading-normal">{mode === "import" ? "Import a container image" : "Build a container from a Dockerfile"}</DialogTitle>
        <DialogClose className="ml-auto p-1 rounded hover:bg-secondary" aria-label="Close"><X className="h-4 w-4" /></DialogClose>
      </div>
      <div className="flex-1 overflow-auto p-3 space-y-3">
        <div className="flex gap-3">
          <label className="flex-1 text-sm">
            <span className="block text-muted-foreground mb-1">Name</span>
            <input data-initial-focus value={name} onChange={(e) => setName(e.target.value)}
              className="w-full rounded-md border bg-background px-2 py-1.5 text-sm" />
          </label>
          <label className="text-sm">
            <span className="block text-muted-foreground mb-1">App port</span>
            <input type="number" value={appPort} onChange={(e) => setAppPort(Number(e.target.value))}
              className="w-28 rounded-md border bg-background px-2 py-1.5 text-sm" />
          </label>
        </div>
        {mode === "import" ? (
          <label className="text-sm block">
            <span className="block text-muted-foreground mb-1">Source image (registry reference)</span>
            <input value={sourceImage} onChange={(e) => setSourceImage(e.target.value)}
              placeholder="git.atom.splittingatom.io/catalyst-containers/… or docker.io/…"
              className="w-full rounded-md border bg-background px-2 py-1.5 text-sm font-mono" />
          </label>
        ) : (
          <div className="text-sm">
            <span className="block text-muted-foreground mb-1">Dockerfile</span>
            <CodeEditor value={dockerfile} onChange={setDockerfile} language="dockerfile"
              height="16rem" aria-label="Dockerfile" />
          </div>
        )}
        {status && (
          <p className="text-sm inline-flex items-center gap-2">
            <RefreshCw className="h-4 w-4 animate-spin" /> Build status: {status}
          </p>
        )}
        {error && <p className="text-sm text-status-error">{error}</p>}
      </div>
      <div className="flex justify-end p-3 border-t">
        <button onClick={submit} disabled={busy || !!buildId}
          className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90 disabled:opacity-50">
          {mode === "import" ? "Import" : buildId ? "Building…" : "Build"}
        </button>
      </div>
    </Modal>
  );
}
