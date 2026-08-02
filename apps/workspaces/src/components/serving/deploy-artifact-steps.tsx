"use client";

import { useCallback, useEffect, useState } from "react";
import { ChevronRight, File as FileIcon, Folder, Loader2, RefreshCw } from "lucide-react";
import { getPvFiles, type PvEntry } from "@/lib/api";
import { formatBytes, isBareBooster, SIGNATURE_PLACEHOLDER } from "@/lib/serving";
import type { Workload } from "@/lib/workload";

export type DeploySource = "upload" | "runtime" | "repo" | "package";

const SOURCES: { id: DeploySource; label: string; blurb: string }[] = [
  { id: "upload", label: "Upload a file",
    blurb: "An artifact from your machine — .tar.gz bundle, or a bare .ubj / .json / .bst booster." },
  { id: "runtime", label: "From a running Runtime",
    blurb: "Pick a file straight off one of your Development Workloads' volumes." },
  { id: "repo", label: "From the project repo",
    blurb: "A path in this project's repository, at any ref." },
  { id: "package", label: "Forgejo package",
    blurb: "A file published to this workspace's package registry." },
];

/** Step 1 — where the artifact comes from. */
export function SourceStep({ selected, onSelect }: {
  selected: DeploySource | null;
  onSelect: (s: DeploySource) => void;
}) {
  return (
    <div className="space-y-2">
      <p className="text-sm text-muted-foreground">Where does the model artifact come from?</p>
      {SOURCES.map((s) => (
        <button key={s.id} type="button" onClick={() => onSelect(s.id)} aria-pressed={selected === s.id}
          className={"w-full rounded-md border px-3 py-2 text-left transition " +
            (selected === s.id ? "border-primary bg-primary/10" : "bg-background hover:bg-secondary")}>
          <span className="font-medium">{s.label}</span>
          <span className="block text-xs text-muted-foreground">{s.blurb}</span>
        </button>
      ))}
    </div>
  );
}

/** Signature JSON textarea — required and prominent for bare boosters. */
export function SignatureInput({ value, onChange, required, filename }: {
  value: string;
  onChange: (v: string) => void;
  required: boolean;
  filename?: string | null;
}) {
  return (
    <div className={required
      ? "rounded-md border border-status-warning/50 bg-status-warning/5 p-3 space-y-1.5"
      : "space-y-1.5"}>
      <label className="block text-sm">
        <span className="text-muted-foreground">
          Signature JSON {required ? "" : "(optional)"}
        </span>
        {required && (
          <span className="block text-xs text-status-warning mt-0.5">
            {filename ? `"${filename}" is` : "Bare boosters are"} a bare booster file — it carries no
            schema, so the input/output signature is required.
          </span>
        )}
        <textarea value={value} onChange={(e) => onChange(e.target.value)}
          placeholder={SIGNATURE_PLACEHOLDER}
          rows={3} spellCheck={false}
          className="mt-1 w-full rounded-md border bg-background px-2 py-1.5 text-xs font-mono" />
      </label>
    </div>
  );
}

/** Upload source — file input plus signature for bare boosters. */
export function UploadArtifact({ file, setFile, signature, setSignature }: {
  file: File | null;
  setFile: (f: File | null) => void;
  signature: string;
  setSignature: (v: string) => void;
}) {
  const bare = file != null && isBareBooster(file.name);
  return (
    <div className="space-y-3">
      <label className="block text-sm">
        <span className="block text-muted-foreground mb-1">
          Model artifact (.tar.gz, .ubj, .json, .bst)
        </span>
        <input type="file" accept=".tar.gz,.tgz,.gz,.ubj,.json,.bst"
          onChange={(e) => setFile(e.target.files?.[0] ?? null)}
          className="block w-full text-sm file:mr-3 file:rounded-md file:border file:bg-background file:px-3 file:py-1.5 file:text-sm file:hover:bg-secondary" />
      </label>
      {file && (
        <p className="text-xs text-muted-foreground font-mono">
          {file.name} · {formatBytes(file.size)}
        </p>
      )}
      <SignatureInput value={signature} onChange={setSignature}
        required={bare} filename={file?.name} />
    </div>
  );
}

/** Directory-listing browser over a Runtime's PV: breadcrumb, clickable dirs,
 * selectable files. 403 = not your Runtime, 409 = not running. */
export function PvBrowser({ runtimeId, selected, onSelect }: {
  runtimeId: string;
  selected: string | null;
  onSelect: (path: string | null) => void;
}) {
  const [cwd, setCwd] = useState("");
  const [entries, setEntries] = useState<PvEntry[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback((path: string) => {
    setEntries(null); setError(null);
    getPvFiles(runtimeId, path)
      .then((r) => setEntries(r.entries))
      .catch((e) => setError((e as Error).message));
  }, [runtimeId]);

  useEffect(() => { setCwd(""); onSelect(null); load(""); }, [runtimeId, load]); // eslint-disable-line react-hooks/exhaustive-deps

  const enter = (dir: string) => {
    const next = cwd ? `${cwd}/${dir}` : dir;
    setCwd(next); onSelect(null); load(next);
  };
  const jump = (idx: number) => {
    const next = cwd.split("/").slice(0, idx + 1).join("/");
    setCwd(next); onSelect(null); load(next);
  };

  const crumbs = cwd ? cwd.split("/") : [];

  return (
    <div className="rounded-md border">
      <div className="flex items-center gap-1 border-b px-2 py-1.5 text-xs overflow-x-auto">
        <button onClick={() => { setCwd(""); onSelect(null); load(""); }}
          className="hover:text-primary font-mono">/</button>
        {crumbs.map((seg, i) => (
          <span key={i} className="flex items-center gap-1">
            <ChevronRight className="h-3 w-3 text-muted-foreground" />
            <button onClick={() => jump(i)} className="hover:text-primary font-mono">{seg}</button>
          </span>
        ))}
        <button onClick={() => load(cwd)} title="Refresh"
          className="ml-auto p-1 rounded hover:bg-secondary">
          <RefreshCw className="h-3 w-3" />
        </button>
      </div>
      <div className="max-h-52 overflow-auto text-xs">
        {error && <p className="px-3 py-2 text-status-error whitespace-pre-wrap">{error}</p>}
        {!error && entries === null && (
          <p className="px-3 py-2 text-muted-foreground flex items-center gap-1.5">
            <Loader2 className="h-3 w-3 animate-spin" /> Listing…
          </p>
        )}
        {!error && entries !== null && entries.length === 0 && (
          <p className="px-3 py-2 text-muted-foreground">(empty directory)</p>
        )}
        {!error && entries !== null && entries.map((e) => {
          const full = cwd ? `${cwd}/${e.name}` : e.name;
          return e.type === "dir" ? (
            <button key={e.name} onClick={() => enter(e.name)}
              className="w-full flex items-center gap-2 px-3 py-1 text-left hover:bg-secondary font-mono">
              <Folder className="h-3.5 w-3.5 text-primary shrink-0" /> {e.name}/
            </button>
          ) : (
            <button key={e.name} onClick={() => onSelect(full)} aria-pressed={selected === full}
              className={"w-full flex items-center gap-2 px-3 py-1 text-left font-mono " +
                (selected === full ? "bg-primary/10 text-primary" : "hover:bg-secondary")}>
              <FileIcon className="h-3.5 w-3.5 shrink-0" />
              <span className="truncate">{e.name}</span>
              <span className="ml-auto text-muted-foreground shrink-0">{formatBytes(e.size)}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
}

/** PV source — pick one of your running dev Runtimes, then browse its volume. */
export function RuntimeArtifact({ runtimes, runtimeId, setRuntimeId, selected, onSelect, signature, setSignature }: {
  runtimes: Workload[];
  runtimeId: string;
  setRuntimeId: (id: string) => void;
  selected: string | null;
  onSelect: (path: string | null) => void;
  signature: string;
  setSignature: (v: string) => void;
}) {
  const bare = selected != null && isBareBooster(selected);
  if (runtimes.length === 0) {
    return (
      <p className="text-sm text-muted-foreground">
        None of your Development Workloads in this project are running — start one, save the model
        file to its volume, then come back. (Upload or repo sources work right now.)
      </p>
    );
  }
  return (
    <div className="space-y-3">
      <label className="block text-sm">
        <span className="block text-muted-foreground mb-1">Runtime</span>
        <select value={runtimeId} onChange={(e) => setRuntimeId(e.target.value)}
          className="rounded-md border bg-background px-3 py-1.5 text-sm w-64">
          <option value="">Pick a running Runtime…</option>
          {runtimes.map((w) => (
            <option key={w.id} value={w.id}>{w.name} ({w.container})</option>
          ))}
        </select>
      </label>
      {runtimeId && <PvBrowser runtimeId={runtimeId} selected={selected} onSelect={onSelect} />}
      {selected && (
        <p className="text-xs text-muted-foreground font-mono">Selected: {selected}</p>
      )}
      <SignatureInput value={signature} onChange={setSignature}
        required={bare} filename={selected?.split("/").pop()} />
    </div>
  );
}

/** Repo source — a path (+ optional ref) in the project's repository. */
export function RepoArtifact({ path, setPath, gitRef, setGitRef, signature, setSignature }: {
  path: string; setPath: (v: string) => void;
  gitRef: string; setGitRef: (v: string) => void;
  signature: string; setSignature: (v: string) => void;
}) {
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-3">
        <label className="block text-sm flex-1 min-w-56">
          <span className="block text-muted-foreground mb-1">Path in the repo</span>
          <input value={path} onChange={(e) => setPath(e.target.value)} spellCheck={false}
            placeholder="models/churn.tar.gz"
            className="w-full rounded-md border bg-background px-3 py-1.5 text-sm font-mono" />
        </label>
        <label className="block text-sm">
          <span className="block text-muted-foreground mb-1">Ref (optional)</span>
          <input value={gitRef} onChange={(e) => setGitRef(e.target.value)} spellCheck={false}
            placeholder="main"
            className="rounded-md border bg-background px-3 py-1.5 text-sm font-mono w-36" />
        </label>
      </div>
      <SignatureInput value={signature} onChange={setSignature}
        required={isBareBooster(path)} filename={path.split("/").pop()} />
    </div>
  );
}

/** Package source — package / version / file in the workspace registry. */
export function PackageArtifact({ pkg, setPkg, version, setVersion, file, setFile, signature, setSignature }: {
  pkg: string; setPkg: (v: string) => void;
  version: string; setVersion: (v: string) => void;
  file: string; setFile: (v: string) => void;
  signature: string; setSignature: (v: string) => void;
}) {
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-3">
        <label className="block text-sm">
          <span className="block text-muted-foreground mb-1">Package</span>
          <input value={pkg} onChange={(e) => setPkg(e.target.value)} spellCheck={false}
            placeholder="churn-model"
            className="rounded-md border bg-background px-3 py-1.5 text-sm font-mono w-44" />
        </label>
        <label className="block text-sm">
          <span className="block text-muted-foreground mb-1">Version (optional)</span>
          <input value={version} onChange={(e) => setVersion(e.target.value)} spellCheck={false}
            placeholder="latest"
            className="rounded-md border bg-background px-3 py-1.5 text-sm font-mono w-32" />
        </label>
        <label className="block text-sm">
          <span className="block text-muted-foreground mb-1">File (optional)</span>
          <input value={file} onChange={(e) => setFile(e.target.value)} spellCheck={false}
            placeholder="model.tar.gz"
            className="rounded-md border bg-background px-3 py-1.5 text-sm font-mono w-44" />
        </label>
      </div>
      <SignatureInput value={signature} onChange={setSignature}
        required={isBareBooster(file)} filename={file || undefined} />
    </div>
  );
}
