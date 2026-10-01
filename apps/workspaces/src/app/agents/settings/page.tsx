"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowLeft, Settings as SettingsIcon } from "lucide-react";
import { PageHeader, useToast } from "@catalyst/ui";
import { AppNav } from "@/components/app-nav";
import { SettingsFields } from "@/components/agents/settings-fields";
import { getEffectiveSettings, getUserSettings, putUserSettings, type EffectiveSettings, type SettingsPatch } from "@/lib/agents";
import { getModelsCatalog, getWorkspaces } from "@/lib/api";
import { SessionError, catalystLoginUrl } from "@/lib/session";
import { usePersistentState } from "@/lib/use-persistent-state";

const WORKSPACE_KEY = "foundry.agents.workspace";

export default function AgentSettingsPage() {
  const toast = useToast();
  const [workspaces, setWorkspaces] = useState<string[] | null>(null);
  const [workspaceRef, setWorkspaceRef] = usePersistentState<string | null>(WORKSPACE_KEY, null);
  const [effective, setEffective] = useState<EffectiveSettings | null>(null);
  const [override, setOverride] = useState<Record<string, unknown> | null>(null);
  const [aliases, setAliases] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [authed, setAuthed] = useState(true);

  const fail = useCallback((e: unknown) => {
    if (e instanceof SessionError) setAuthed(false);
    else setError(e instanceof Error ? e.message : String(e));
  }, []);

  useEffect(() => {
    getWorkspaces().then((ws) => setWorkspaces(ws.map((w) => w.name))).catch(fail);
    getModelsCatalog().then((c) => setAliases(c.aliases.map((a) => a.alias))).catch(() => {});
  }, [fail]);
  useEffect(() => {
    if (!workspaces || workspaces.length === 0) return;
    if (!workspaceRef || !workspaces.includes(workspaceRef)) setWorkspaceRef(workspaces[0]);
  }, [workspaces, workspaceRef, setWorkspaceRef]);

  // Loads and writes are sequenced: a slow older reply never overwrites a newer one, and a
  // workspace switch invalidates everything in flight for the previous workspace.
  const seq = useRef(0);
  const [pending, setPending] = useState(false);
  const reload = useCallback(async () => {
    if (!workspaceRef) return;
    const my = ++seq.current;
    setError(null);
    try {
      const [eff, ov] = await Promise.all([getEffectiveSettings(workspaceRef), getUserSettings(workspaceRef)]);
      if (my !== seq.current) return;
      setEffective(eff);
      setOverride(ov);
    } catch (e) {
      if (my === seq.current) fail(e);
    }
  }, [workspaceRef, fail]);
  useEffect(() => { setEffective(null); setOverride(null); void reload(); }, [reload]);

  /** Rejects on failure so the caller (the toggle) can roll back its own state. */
  const write = useCallback(async (level: "user_global" | "user_workspace", patch: SettingsPatch) => {
    if (!workspaceRef) throw new Error("no workspace selected");
    const target = workspaceRef;
    setPending(true);
    try {
      await putUserSettings(level === "user_workspace" ? target : null, patch);
      toast.success(level === "user_workspace" ? `Saved for ${target}` : "Saved for all workspaces");
      await reload();
    } catch (e) {
      fail(e);
      throw e;
    } finally {
      setPending(false);
    }
  }, [workspaceRef, reload, fail, toast]);

  if (!authed) {
    return (
      <AppNav active="agents">
        <div className="rounded-lg border bg-card p-8 text-center max-w-md mx-auto">
          <h1 className="text-xl font-semibold">Sign in to Catalyst</h1>
          <a href={catalystLoginUrl()} className="inline-block mt-4 rounded-md bg-primary text-primary-foreground px-4 py-2 text-sm font-medium">Go to sign in</a>
        </div>
      </AppNav>
    );
  }

  return (
    <AppNav active="agents">
      <a href="/agents" className="mb-3 inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground"><ArrowLeft className="h-4 w-4" /> Back to Agents</a>
      <PageHeader
        title={<span className="inline-flex items-center gap-2"><SettingsIcon className="h-6 w-6 text-primary" /> Agent settings</span>}
        description="Each value shows where it comes from: your override for this workspace beats your defaults, which beat the workspace's defaults, which beat the platform."
        actions={
          <select aria-label="Workspace" className="rounded-md border bg-card px-2 py-1.5 text-sm" value={workspaceRef ?? ""} onChange={(e) => setWorkspaceRef(e.target.value)}>
            {(workspaces ?? []).map((w) => <option key={w} value={w}>{w}</option>)}
          </select>
        }
      />
      {error && <p className="mb-3 rounded-md border border-status-error/40 bg-status-error/5 px-3 py-2 text-sm text-status-error">{error}</p>}
      {effective && workspaceRef ? (
        <SettingsFields key={workspaceRef} workspaceRef={workspaceRef} effective={effective} override={override} aliases={aliases} onWrite={write} pending={pending} />
      ) : (
        <p className="text-sm text-muted-foreground">Loading…</p>
      )}
    </AppNav>
  );
}
