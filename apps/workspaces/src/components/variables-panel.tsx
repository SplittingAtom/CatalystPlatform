"use client";

import { useCallback, useEffect, useState } from "react";
import { ChevronDown, ChevronRight, KeyRound, Layers, Lock, Pencil, Plus, Save, Trash2, X } from "lucide-react";
import { Card, CardAction, CardContent, CardHeader, CardTitle, EmptyState, useConfirm, useToast } from "@catalyst/ui";
import {
  createEnvVar, deleteEnvVar, getEffectiveEnv, getEnvVars, updateEnvVar,
  type EffectiveEnvSet, type EnvScopeLevel, type EnvSource, type EnvVar, type EnvVarType,
} from "@/lib/api";
import { usePersistentState } from "@/lib/use-persistent-state";

const LEVEL_LABEL: Record<EnvScopeLevel, string> = {
  platform: "Platform", workspace: "Workspace", project: "Project",
};

function sourceLabel(s: EnvSource): string {
  if (s.level === "system") return "system";
  return s.scope_ref ? `${s.level}:${s.scope_ref}` : s.level;
}

/** Small uppercase-tag badge, mirroring the "private" / "auto-hibernated" tags
 * already used across Workspaces panels. */
function Tag({ children, tone }: { children: React.ReactNode; tone?: "primary" | "info" | "muted" }) {
  const cls = tone === "primary" ? "border-primary/40 text-primary"
    : tone === "info" ? "border-status-info/40 text-status-info"
    : "text-muted-foreground";
  return <span className={`text-xs border rounded px-1.5 ${cls}`}>{children}</span>;
}

function TypeBadge({ type }: { type: EnvVarType | "system-managed" }) {
  if (type === "secret") return <Tag tone="primary"><Lock className="h-2.5 w-2.5 inline -mt-0.5 mr-0.5" />secret</Tag>;
  if (type === "system-managed") return <Tag tone="info">system-managed</Tag>;
  return <Tag>plain</Tag>;
}

/**
 * Environment variables & secrets for one scope level (platform / workspace /
 * project) of the hierarchical env-var system (WS spec 2e20b90c). Renders
 * only what the BFF returns — all reservation, uniqueness, and authz rules
 * are enforced server-side; errors surface inline via `detail`.
 *
 * `collapsible` (spec e9523fa8 D1) folds the panel behind a header with a
 * count badge — the Project page shows it last and collapsed by default, since
 * configuration is consulted far less often than the compute above it. Every
 * other surface keeps the always-open panel.
 */
export function VariablesPanel({ level, scopeRef, collapsible = false }:
  { level: EnvScopeLevel; scopeRef?: string; collapsible?: boolean }) {
  const toast = useToast();
  const confirm = useConfirm();
  const projectRef = level === "project" ? scopeRef : undefined;
  const [expanded, setExpanded] = usePersistentState<boolean>(
    collapsible ? `foundry.variables.expanded.${level}:${scopeRef ?? ""}` : null,
    !collapsible,
  );
  const open = !collapsible || expanded;

  const [tab, setTab] = useState<"level" | "effective">("level");
  const [rows, setRows] = useState<EnvVar[] | null>(null);
  const [effective, setEffective] = useState<EffectiveEnvSet | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  // Add-variable form
  const [newKey, setNewKey] = useState("");
  const [newType, setNewType] = useState<EnvVarType>("plain");
  const [newValue, setNewValue] = useState("");
  const [newDesc, setNewDesc] = useState("");
  const [addError, setAddError] = useState<string | null>(null);
  const [addBusy, setAddBusy] = useState(false);

  // Inline edit
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editValue, setEditValue] = useState("");
  const [editDesc, setEditDesc] = useState("");
  const [editReplaceSecret, setEditReplaceSecret] = useState(false);
  const [editError, setEditError] = useState<string | null>(null);
  const [editBusy, setEditBusy] = useState(false);

  const load = useCallback(() => {
    setLoadError(null);
    // Rows load even while collapsed — the header badge counts them.
    getEnvVars(level, scopeRef).then(setRows).catch((e) => setLoadError((e as Error).message));
    // The effective set only feeds the expanded view; don't pay for it collapsed.
    if (projectRef && open) {
      getEffectiveEnv(projectRef).then(setEffective).catch(() => setEffective(null));
    }
  }, [level, scopeRef, projectRef, open]);

  useEffect(load, [load]);

  // Rows at this level whose key also shows up higher in the effective
  // resolution chain — i.e. this level's value is the one that wins.
  const shadowsByKey = new Map<string, EnvSource[]>();
  if (effective) {
    for (const e of effective.entries) {
      if (e.source.level === level && (e.source.scope_ref ?? null) === (scopeRef ?? null) && e.shadows.length > 0) {
        shadowsByKey.set(e.key, e.shadows);
      }
    }
  }

  const onAdd = async () => {
    const key = newKey.trim();
    if (!key) return;
    if (newType === "secret" && !newValue) { setAddError("secret value is required"); return; }
    setAddBusy(true); setAddError(null);
    try {
      await createEnvVar({
        scope_level: level, scope_ref: scopeRef, key, type: newType,
        value: newValue, description: newDesc || undefined,
      });
      toast.success("Variable added");
      setNewKey(""); setNewValue(""); setNewDesc(""); setNewType("plain");
      load();
    } catch (e) {
      setAddError((e as Error).message);
    } finally {
      setAddBusy(false);
    }
  };

  const onToggleEnabled = async (row: EnvVar) => {
    try {
      await updateEnvVar(row.id, { enabled: !row.enabled });
      load();
    } catch (e) {
      toast.error((e as Error).message);
    }
  };

  const startEdit = (row: EnvVar) => {
    setEditingId(row.id);
    setEditValue(row.type === "plain" ? row.value ?? "" : "");
    setEditDesc(row.description ?? "");
    setEditReplaceSecret(false);
    setEditError(null);
  };
  const cancelEdit = () => setEditingId(null);

  const saveEdit = async (row: EnvVar) => {
    setEditBusy(true); setEditError(null);
    try {
      const body: { value?: string; description?: string } = { description: editDesc || undefined };
      if (row.type === "plain") body.value = editValue;
      else if (editReplaceSecret && editValue) body.value = editValue;
      await updateEnvVar(row.id, body);
      toast.success("Variable updated");
      setEditingId(null);
      load();
    } catch (e) {
      setEditError((e as Error).message);
    } finally {
      setEditBusy(false);
    }
  };

  const onDelete = async (row: EnvVar) => {
    if (!(await confirm({
      title: `Delete variable "${row.key}"?`,
      description: "This can't be undone.",
      confirmLabel: "Delete variable",
      destructive: true,
    }))) return;
    try {
      await deleteEnvVar(row.id);
      toast.success("Variable deleted");
      load();
    } catch (e) {
      toast.error((e as Error).message);
    }
  };

  return (
    <Card>
      <CardHeader>
        {collapsible ? (
          <CardTitle>
            <button type="button" onClick={() => setExpanded(!expanded)}
              aria-expanded={open}
              className="flex items-center gap-2 text-lg font-semibold hover:text-primary transition">
              {open ? <ChevronDown className="h-4 w-4 text-muted-foreground" />
                : <ChevronRight className="h-4 w-4 text-muted-foreground" />}
              <KeyRound className="h-5 w-5 text-primary" /> Variables — {LEVEL_LABEL[level]}
              {rows !== null && (
                <span className="rounded-full border px-2 py-0.5 text-xs font-normal text-muted-foreground"
                  title={`${rows.length} variable${rows.length === 1 ? "" : "s"} at this level`}>
                  {rows.length}
                </span>
              )}
            </button>
          </CardTitle>
        ) : (
          <CardTitle as="h2" className="flex items-center gap-2 text-lg">
            <KeyRound className="h-5 w-5 text-primary" /> Variables — {LEVEL_LABEL[level]}
          </CardTitle>
        )}
        {projectRef && open && (
          <CardAction>
            <div className="flex items-center gap-1 text-sm">
              <button onClick={() => setTab("level")}
                className={`rounded-md border px-3 py-1.5 ${tab === "level" ? "bg-secondary text-foreground" : "text-muted-foreground hover:bg-secondary/50"}`}>
                This level
              </button>
              <button onClick={() => setTab("effective")}
                className={`inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 ${tab === "effective" ? "bg-secondary text-foreground" : "text-muted-foreground hover:bg-secondary/50"}`}>
                <Layers className="h-3.5 w-3.5" /> Effective
              </button>
            </div>
          </CardAction>
        )}
      </CardHeader>

      {open && (<CardContent>
      {loadError && (
        <div className="rounded-md border border-status-error/40 bg-status-error/5 px-3 py-2 text-sm text-status-error mb-3">
          {loadError}
        </div>
      )}

      {tab === "level" || !projectRef ? (
        <>
          <div className="flex flex-wrap items-end gap-3 pb-4 border-b">
            <label className="text-sm">
              <span className="block text-muted-foreground mb-1">Key</span>
              <input value={newKey} onChange={(e) => setNewKey(e.target.value)}
                placeholder="MY_VARIABLE" spellCheck={false}
                className="rounded-md border bg-background px-3 py-1.5 text-sm font-mono w-44" />
            </label>
            <label className="text-sm">
              <span className="block text-muted-foreground mb-1">Type</span>
              <div className="flex items-center gap-3 h-[34px]">
                <label className="flex items-center gap-1.5">
                  <input type="radio" name="new-env-type" checked={newType === "plain"}
                    onChange={() => setNewType("plain")} />
                  plain
                </label>
                <label className="flex items-center gap-1.5">
                  <input type="radio" name="new-env-type" checked={newType === "secret"}
                    onChange={() => setNewType("secret")} />
                  secret
                </label>
              </div>
            </label>
            <label className="text-sm">
              <span className="block text-muted-foreground mb-1">{newType === "secret" ? "Secret value" : "Value"}</span>
              <input type={newType === "secret" ? "password" : "text"} value={newValue}
                onChange={(e) => setNewValue(e.target.value)} autoComplete="new-password"
                className="rounded-md border bg-background px-3 py-1.5 text-sm w-48" />
            </label>
            <label className="text-sm">
              <span className="block text-muted-foreground mb-1">Description</span>
              <input value={newDesc} onChange={(e) => setNewDesc(e.target.value)}
                placeholder="optional" className="rounded-md border bg-background px-3 py-1.5 text-sm w-48" />
            </label>
            <button onClick={onAdd} disabled={addBusy || !newKey.trim()}
              className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90 disabled:opacity-50">
              <Plus className="h-4 w-4" /> {addBusy ? "Adding…" : "Add variable"}
            </button>
          </div>
          {addError && <p className="text-sm text-status-error mt-2">{addError}</p>}

          <div className="pt-3">
            {rows === null ? (
              <p className="text-sm text-muted-foreground">Loading…</p>
            ) : rows.length === 0 ? (
              <EmptyState icon={<KeyRound />} title="No variables at this level"
                description="Add one above — it applies to everything provisioned under this scope." />
            ) : (
              <ul className="space-y-2">
                {rows.map((row) => (
                  <li key={row.id} className="rounded-md border px-3 py-2 text-sm">
                    {editingId === row.id ? (
                      <div className="flex flex-wrap items-end gap-3">
                        <span className="font-mono font-medium">{row.key}</span>
                        <TypeBadge type={row.type} />
                        {row.type === "plain" ? (
                          <label className="text-sm">
                            <span className="block text-muted-foreground mb-1">Value</span>
                            <input value={editValue} onChange={(e) => setEditValue(e.target.value)}
                              className="rounded-md border bg-background px-3 py-1.5 text-sm w-48" />
                          </label>
                        ) : (
                          <label className="text-sm">
                            <span className="flex items-center gap-1.5 text-muted-foreground mb-1">
                              <input type="checkbox" checked={editReplaceSecret}
                                onChange={(e) => setEditReplaceSecret(e.target.checked)} />
                              Replace secret
                            </span>
                            <input type="password" value={editValue} disabled={!editReplaceSecret}
                              onChange={(e) => setEditValue(e.target.value)} autoComplete="new-password"
                              placeholder="•••••••• (unchanged)"
                              className="rounded-md border bg-background px-3 py-1.5 text-sm w-48 disabled:opacity-50" />
                          </label>
                        )}
                        <label className="text-sm">
                          <span className="block text-muted-foreground mb-1">Description</span>
                          <input value={editDesc} onChange={(e) => setEditDesc(e.target.value)}
                            className="rounded-md border bg-background px-3 py-1.5 text-sm w-48" />
                        </label>
                        <button onClick={() => saveEdit(row)} disabled={editBusy}
                          className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90 disabled:opacity-50">
                          <Save className="h-4 w-4" /> Save
                        </button>
                        <button onClick={cancelEdit}
                          className="inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm hover:bg-secondary">
                          <X className="h-4 w-4" /> Cancel
                        </button>
                        {editError && <p className="text-sm text-status-error w-full">{editError}</p>}
                      </div>
                    ) : (
                      <div className="flex items-center gap-3">
                        <label className="flex items-center gap-2" title={row.enabled ? "Enabled — click to disable" : "Disabled — click to enable"}>
                          <input type="checkbox" checked={row.enabled} onChange={() => onToggleEnabled(row)} />
                        </label>
                        <span className="font-mono font-medium">{row.key}</span>
                        <TypeBadge type={row.type} />
                        <span className="text-muted-foreground font-mono text-xs">
                          {row.type === "secret" ? (row.is_set ? "••••••" : "(not set)") : (row.value ?? "")}
                        </span>
                        {shadowsByKey.has(row.key) && (
                          <span title={`Overrides: ${shadowsByKey.get(row.key)!.map(sourceLabel).join(", ")}`}>
                            <Tag tone="info">shadows {shadowsByKey.get(row.key)!.map(sourceLabel).join(", ")}</Tag>
                          </span>
                        )}
                        {!row.enabled && <Tag>disabled</Tag>}
                        {row.description && <span className="text-xs text-muted-foreground truncate max-w-xs">{row.description}</span>}
                        <div className="ml-auto flex items-center gap-1">
                          <button onClick={() => startEdit(row)} title="Edit"
                            className="p-1.5 rounded hover:bg-secondary"><Pencil className="h-4 w-4" /></button>
                          <button onClick={() => onDelete(row)} title="Delete"
                            className="p-1.5 rounded hover:bg-secondary text-status-error"><Trash2 className="h-4 w-4" /></button>
                        </div>
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </>
      ) : (
        <div className="pt-1">
          {effective === null ? (
            <p className="text-sm text-muted-foreground">Loading effective set…</p>
          ) : effective.entries.length === 0 ? (
            <EmptyState icon={<Layers />} title="No effective variables"
              description="Nothing resolves for this project across platform, workspace, and project scopes." />
          ) : (
            <ul className="space-y-2">
              {effective.entries.map((e) => (
                <li key={e.key} className="flex items-center gap-3 rounded-md border px-3 py-2 text-sm">
                  <span className="font-mono font-medium">{e.key}</span>
                  <TypeBadge type={e.type} />
                  <span className="text-muted-foreground font-mono text-xs">
                    {e.type === "system-managed" ? "—" : e.value ?? "—"}
                  </span>
                  <Tag tone="primary">{sourceLabel(e.source)}</Tag>
                  {e.shadows.length > 0 && (
                    <span className="text-xs text-muted-foreground" title="Lower-priority values this one overrides">
                      overrides {e.shadows.map(sourceLabel).join(", ")}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      <p className="text-xs text-muted-foreground mt-3 pt-3 border-t">
        Environment changes apply on next resume — running Workloads keep the values they started
        with until hibernated and resumed (or reprovisioned).
      </p>
      </CardContent>)}
    </Card>
  );
}
