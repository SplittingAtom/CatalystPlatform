"use client";

import { useEffect, useMemo, useState } from "react";
import { getTree } from "@/lib/api";
import {
  APP_PRESETS, buildAppCommand, findPreset, suggestEntry,
  type AppContainerSlug, type AppPresetId,
} from "@/lib/app-presets";

const MAX_FILES_SHOWN = 500;

/**
 * Run-from-repo process config for an Application Workload: framework preset,
 * entry file (picked from the repo tree), port, command preview, health path.
 *
 * The dialog owns the state; this component synthesizes `command` from
 * preset + entry + port until the user edits it by hand (`commandDirty`).
 */
export function RepoAppConfig(p: {
  owner: string; repo: string;
  preset: AppPresetId; setPreset: (v: AppPresetId) => void;
  customRuntime: AppContainerSlug; setCustomRuntime: (v: AppContainerSlug) => void;
  entryFile: string; setEntryFile: (v: string) => void;
  appPort: number; setAppPort: (v: number) => void;
  command: string; setCommand: (v: string) => void;
  commandDirty: boolean; setCommandDirty: (v: boolean) => void;
  healthPath: string; setHealthPath: (v: string) => void;
}) {
  const preset = findPreset(p.preset);
  const [files, setFiles] = useState<string[] | null>(null);
  const [treeError, setTreeError] = useState<string | null>(null);
  const [filter, setFilter] = useState("");

  useEffect(() => {
    getTree(p.owner, p.repo)
      .then((r) => setFiles(r.tree.filter((e) => e.type === "blob").map((e) => e.path)))
      .catch((e) => setTreeError((e as Error).message || "cannot list repo files"));
  }, [p.owner, p.repo]);

  const candidates = useMemo(() => {
    if (!files || preset.entryExtensions.length === 0) return [];
    const matching = files.filter((f) => preset.entryExtensions.some((ext) => f.endsWith(ext)));
    const needle = filter.trim().toLowerCase();
    return (needle ? matching.filter((f) => f.toLowerCase().includes(needle)) : matching)
      .slice(0, MAX_FILES_SHOWN);
  }, [files, preset, filter]);

  const resynth = (presetId: AppPresetId, entry: string, port: number) => {
    if (p.commandDirty) return;
    p.setCommand(buildAppCommand(findPreset(presetId), entry, port));
  };

  // Once the tree loads, suggest a conventional entry file if none is picked.
  useEffect(() => {
    if (files && !p.entryFile && preset.entryExtensions.length > 0) {
      const suggestion = suggestEntry(preset, files);
      if (suggestion) {
        p.setEntryFile(suggestion);
        if (!p.commandDirty) {
          p.setCommand(buildAppCommand(preset, suggestion, p.appPort));
        }
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [files]);

  const onPreset = (id: AppPresetId) => {
    const next = findPreset(id);
    const entry = files ? suggestEntry(next, files) : (next.fixedEntry ?? "");
    p.setPreset(id);
    p.setEntryFile(entry);
    p.setAppPort(next.defaultPort);
    p.setHealthPath(next.healthPath ?? "");
    p.setCommandDirty(false);
    p.setCommand(buildAppCommand(next, entry, next.defaultPort));
  };

  const onEntry = (entry: string) => {
    p.setEntryFile(entry);
    resynth(p.preset, entry, p.appPort);
  };

  const onPort = (port: number) => {
    p.setAppPort(port);
    resynth(p.preset, p.entryFile, port);
  };

  const isCustom = preset.id === "custom";
  const hasPicker = preset.entryExtensions.length > 0 && !preset.fixedEntry;

  return (
    <div className="w-full space-y-3">
      <div className="flex flex-wrap items-end gap-3">
        <label className="text-sm">
          <span className="block text-muted-foreground mb-1">Framework</span>
          <select value={p.preset} onChange={(e) => onPreset(e.target.value as AppPresetId)}
            className="rounded-md border bg-background px-3 py-1.5 text-sm w-44">
            {APP_PRESETS.map((ap) => <option key={ap.id} value={ap.id}>{ap.label}</option>)}
          </select>
        </label>

        {isCustom && (
          <label className="text-sm">
            <span className="block text-muted-foreground mb-1">Runtime</span>
            <select value={p.customRuntime}
              onChange={(e) => p.setCustomRuntime(e.target.value as AppContainerSlug)}
              className="rounded-md border bg-background px-3 py-1.5 text-sm w-36">
              <option value="python-app">Python</option>
              <option value="node-app">Node.js</option>
            </select>
          </label>
        )}

        <label className="text-sm">
          <span className="block text-muted-foreground mb-1">App port</span>
          <input type="number" min={1} max={65535} value={p.appPort}
            onChange={(e) => onPort(Number(e.target.value))}
            className="rounded-md border bg-background px-3 py-1.5 text-sm w-24" />
        </label>

        <label className="text-sm">
          <span className="block text-muted-foreground mb-1">Health path (optional)</span>
          <input value={p.healthPath} placeholder="/health" spellCheck={false}
            onChange={(e) => p.setHealthPath(e.target.value)}
            className="rounded-md border bg-background px-3 py-1.5 text-sm w-36 font-mono" />
        </label>
      </div>

      {preset.fixedEntry && (
        <p className="text-xs text-muted-foreground">
          Runs <span className="font-mono">{preset.fixedEntry}</span>
          {files && !files.includes(preset.fixedEntry) && (
            <span className="text-status-error"> — not found in this repo</span>
          )}
        </p>
      )}

      {hasPicker && (
        <div className="text-sm">
          <span className="block text-muted-foreground mb-1">Entry file</span>
          {treeError ? (
            <p className="text-xs text-status-error">
              Cannot list repo files: {treeError}. Type the path in the command below.
            </p>
          ) : files === null ? (
            <p className="text-xs text-muted-foreground">Loading repo files…</p>
          ) : candidates.length === 0 && !filter ? (
            <p className="text-xs text-muted-foreground">
              No {preset.entryExtensions.join("/")} files found in this repo.
            </p>
          ) : (
            <>
              <input value={filter} onChange={(e) => setFilter(e.target.value)}
                placeholder="Filter files…" spellCheck={false}
                className="rounded-md border bg-background px-3 py-1.5 text-sm w-64 font-mono mb-1 block" />
              <div className="max-h-36 overflow-auto rounded-md border divide-y">
                {candidates.map((f) => (
                  <button key={f} type="button" onClick={() => onEntry(f)}
                    aria-pressed={p.entryFile === f}
                    className={"w-full px-3 py-1 text-left text-xs font-mono transition " +
                      (p.entryFile === f ? "bg-primary/10 text-primary" : "hover:bg-secondary")}>
                    {f}
                  </button>
                ))}
              </div>
            </>
          )}
        </div>
      )}

      <label className="text-sm block">
        <span className="block text-muted-foreground mb-1">
          Run command
          {p.commandDirty && (
            <button type="button" className="ml-2 text-primary hover:underline"
              onClick={() => {
                p.setCommandDirty(false);
                p.setCommand(buildAppCommand(preset, p.entryFile, p.appPort));
              }}>
              Reset to preset
            </button>
          )}
        </span>
        <textarea value={p.command} rows={2} spellCheck={false}
          placeholder="foundry-app-run -- <your command>"
          onChange={(e) => { p.setCommand(e.target.value); p.setCommandDirty(true); }}
          className="w-full rounded-md border bg-background px-3 py-1.5 text-xs font-mono" />
        <span className="block text-xs text-muted-foreground mt-1">
          Dependencies install automatically (requirements.txt / package.json).
          A <span className="font-mono">foundry.yaml</span> in the repo root overrides this config.
        </span>
      </label>
    </div>
  );
}
