"use client";

import { useEffect, useRef, useState } from "react";
import { Plus, Trash2 } from "lucide-react";
import { getPypiVersions, type PackageReq } from "@/lib/api";

/** Parse requirements.txt text into {name, version} rows. Handles ==, >=,
 * <=, ~=, comments, and blank lines. */
export function parseRequirements(text: string): PackageReq[] {
  const out: PackageReq[] = [];
  for (const raw of text.split("\n")) {
    const line = raw.replace(/#.*$/, "").trim();
    if (!line || line.startsWith("-")) continue;
    const m = line.match(/^([A-Za-z0-9._-]+(?:\[[A-Za-z0-9,_-]+\])?)\s*(?:(==|>=|<=|~=|>|<)\s*([A-Za-z0-9.*+!_-]+))?/);
    if (m?.[1]) out.push(m[3] ? { name: m[1], version: m[3] } : { name: m[1] });
  }
  return out;
}

/** PEP 508 project name — only these are worth a PyPI lookup. */
const PYPI_NAME_RE = /^[A-Za-z0-9]([A-Za-z0-9._-]*[A-Za-z0-9])?$/;
const LOOKUP_DEBOUNCE_MS = 450;

/** Per-row pin selector: lists the library's PyPI releases (BFF-cached) so
 * the pinned version can be changed in place. Empty value = track latest.
 * Falls back to a plain label when the lookup fails (private packages). */
function RowVersionSelect({ req, onVersion }:
  { req: PackageReq; onVersion: (v: string | null) => void }) {
  const [versions, setVersions] = useState<string[] | null>(null);
  const [latest, setLatest] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    // Strip extras ("pkg[extra]") — PyPI knows the bare project name.
    const bare = req.name.replace(/\[.*$/, "");
    if (!PYPI_NAME_RE.test(bare)) { setFailed(true); return; }
    let cancelled = false;
    getPypiVersions(bare)
      .then((r) => { if (!cancelled) { setVersions(r.versions); setLatest(r.latest ?? null); } })
      .catch(() => { if (!cancelled) setFailed(true); });
    return () => { cancelled = true; };
  }, [req.name]);

  if (failed || versions === null) {
    return (
      <span className="text-muted-foreground text-xs" title={failed ? "Version list unavailable" : "Loading versions…"}>
        {req.version ? `==${req.version}` : "latest"}
      </span>
    );
  }
  // A pin that PyPI no longer lists (yanked / private mirror) must stay selectable.
  const known = req.version && !versions.includes(req.version) ? [req.version, ...versions] : versions;
  return (
    <select value={req.version ?? ""} title="Pinned version in this bundle"
      onChange={(e) => onVersion(e.target.value || null)}
      className="w-40 rounded border bg-background px-1.5 py-0.5 text-xs font-mono text-muted-foreground">
      <option value="">latest{latest ? ` (${latest})` : ""}</option>
      {known.map((v) => <option key={v} value={v}>{v}</option>)}
    </select>
  );
}

type Lookup =
  | { state: "idle" }
  | { state: "loading" }
  | { state: "ok"; latest?: string | null; versions: string[] }
  | { state: "failed"; message: string };

/** Editable requirement rows + add-one control, shared by create and edit.
 * Typing a library name looks it up on PyPI (via the BFF) and turns the
 * version field into a dropdown of "latest" + every release; if the lookup
 * fails, the free-text version input remains as a fallback. */
export function ReqEditor({ reqs, onChange }: { reqs: PackageReq[]; onChange: (r: PackageReq[]) => void }) {
  const [name, setName] = useState("");
  const [version, setVersion] = useState("latest");
  const [lookup, setLookup] = useState<Lookup>({ state: "idle" });
  const seq = useRef(0);

  useEffect(() => {
    const n = name.trim();
    const id = ++seq.current;
    setVersion("latest");
    if (!PYPI_NAME_RE.test(n)) {
      setLookup({ state: "idle" });
      return;
    }
    setLookup({ state: "loading" });
    const timer = setTimeout(async () => {
      try {
        const res = await getPypiVersions(n);
        if (seq.current === id) {
          setLookup({ state: "ok", latest: res.latest, versions: res.versions });
        }
      } catch (e) {
        if (seq.current === id) {
          setLookup({ state: "failed", message: (e as Error).message });
        }
      }
    }, LOOKUP_DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [name]);

  const add = () => {
    const n = name.trim();
    if (!n) return;
    const v = version.trim();
    onChange([...reqs, v && v !== "latest" ? { name: n, version: v } : { name: n }]);
    setName("");
  };

  return (
    <div>
      <ul className="divide-y rounded border bg-background/60 mb-2 max-h-48 overflow-auto">
        {reqs.length === 0 && <li className="px-3 py-2 text-xs text-muted-foreground">No packages yet — add below or drop a requirements.txt.</li>}
        {reqs.map((r, i) => (
          <li key={`${r.name}-${i}`} className="flex items-center gap-2 px-3 py-1.5 text-sm font-mono">
            <span>{r.name}</span>
            <RowVersionSelect req={r}
              onVersion={(v) => onChange(reqs.map((x, j) =>
                j !== i ? x : (v ? { name: x.name, version: v } : { name: x.name })))} />
            <button onClick={() => onChange(reqs.filter((_, j) => j !== i))} title="Remove"
              className="ml-auto p-1 rounded hover:bg-secondary text-status-error"><Trash2 className="h-3.5 w-3.5" /></button>
          </li>
        ))}
      </ul>
      <div className="flex flex-wrap items-center gap-2">
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder="package name"
          onKeyDown={(e) => e.key === "Enter" && add()}
          className="flex-1 rounded-md border bg-background px-2 py-1.5 text-sm font-mono" />
        {lookup.state === "ok" ? (
          <select value={version} onChange={(e) => setVersion(e.target.value)}
            className="w-44 rounded-md border bg-background px-2 py-1.5 text-sm font-mono">
            <option value="latest">latest{lookup.latest ? ` (${lookup.latest})` : ""}</option>
            {lookup.versions.map((v) => <option key={v} value={v}>{v}</option>)}
          </select>
        ) : (
          <input value={version === "latest" ? "" : version} onChange={(e) => setVersion(e.target.value)}
            placeholder="version (optional)" onKeyDown={(e) => e.key === "Enter" && add()}
            className="w-44 rounded-md border bg-background px-2 py-1.5 text-sm font-mono" />
        )}
        <button onClick={add} className="inline-flex items-center gap-1 rounded-md border px-2.5 py-1.5 text-sm hover:bg-secondary">
          <Plus className="h-4 w-4" /> Add
        </button>
      </div>
      <p className="mt-1 text-xs text-muted-foreground min-h-4" aria-live="polite">
        {lookup.state === "loading" && "Looking up versions on PyPI…"}
        {lookup.state === "ok" &&
          `${lookup.versions.length} version${lookup.versions.length === 1 ? "" : "s"} on PyPI${lookup.latest ? ` · latest ${lookup.latest}` : ""}`}
        {lookup.state === "failed" && `${lookup.message} — enter a version manually if needed`}
      </p>
    </div>
  );
}
