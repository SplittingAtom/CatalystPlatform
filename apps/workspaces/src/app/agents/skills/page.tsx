"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { Puzzle } from "lucide-react";
import { AgentsSubnav } from "@/components/agents/agents-subnav";
import { Card, CardContent, PageHeader, useToast } from "@catalyst/ui";
import { AppNav } from "@/components/app-nav";
import { SkillEditor, type SkillDraft } from "@/components/agents/skill-editor";
import { SkillList, isSkillEditable } from "@/components/agents/skill-list";
import { SkillViewer } from "@/components/agents/skill-viewer";
import {
  createSkill, deprecateSkill, effectiveSkills, forkSkillSlug, getEffectiveSettings, getSkill, isSkillDefaultOn, listSkills, newSkillVersion, putUserSettings, toggleDisabledSkillIds, toggleSkillIds,
  type SkillFiles, type SkillRow,
} from "@/lib/agents";
import { ensureAgent, syncPodSkills } from "@/lib/agents";
import { getWorkspaces } from "@/lib/api";
import { SessionError, catalystLoginUrl } from "@/lib/session";
import { usePersistentState } from "@/lib/use-persistent-state";

const WORKSPACE_KEY = "foundry.agents.workspace";
const EMPTY: SkillDraft = { slug: "", files: { "SKILL.md": "---\nname: \ndescription: \n---\n" } };

export default function AgentSkillsPage() {
  const toast = useToast();
  const [workspaces, setWorkspaces] = useState<string[] | null>(null);
  const [workspaceRef, setWorkspaceRef] = usePersistentState<string | null>(WORKSPACE_KEY, null);
  const [rows, setRows] = useState<SkillRow[]>([]);
  const [enabledIds, setEnabledIds] = useState<string[]>([]);
  const [disabledIds, setDisabledIds] = useState<string[]>([]); // default-on skills the user turned off
  const [editing, setEditing] = useState<SkillRow | null>(null);
  const [viewing, setViewing] = useState<{ skill: SkillRow; files: SkillFiles } | null>(null);
  const [draft, setDraft] = useState<SkillDraft | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [authed, setAuthed] = useState(true);

  const fail = useCallback((e: unknown) => {
    if (e instanceof SessionError) setAuthed(false);
    else setError(e instanceof Error ? e.message : String(e));
  }, []);

  useEffect(() => { getWorkspaces().then((ws) => setWorkspaces(ws.map((w) => w.name))).catch(fail); }, [fail]);
  useEffect(() => {
    if (!workspaces || workspaces.length === 0) return;
    if (!workspaceRef || !workspaces.includes(workspaceRef)) setWorkspaceRef(workspaces[0]);
  }, [workspaces, workspaceRef, setWorkspaceRef]);

  const reload = useCallback(() => {
    if (!workspaceRef) return;
    setError(null);
    Promise.all([listSkills(workspaceRef), getEffectiveSettings(workspaceRef)])
      .then(([skills, eff]) => {
        setRows(skills);
        const v = eff.fields.enabled_skills?.value;
        setEnabledIds(Array.isArray(v) ? v.map(String) : []);
        const d = eff.fields.disabled_skills?.value;
        setDisabledIds(Array.isArray(d) ? d.map(String) : []);
      })
      .catch(fail);
  }, [workspaceRef, fail]);
  useEffect(reload, [reload]);

  const skills = useMemo(() => effectiveSkills(rows), [rows]);

  /** Per-user toggle (user-global level): the enabled list is the full set of skill ids. */
  const toggle = useCallback(async (skill: SkillRow, on: boolean) => {
    // a default-on skill is governed by the opt-out list; everything else by the enabled list
    const defaultOn = isSkillDefaultOn(skill);
    const previous = defaultOn ? disabledIds : enabledIds;
    if (defaultOn) setDisabledIds(toggleDisabledSkillIds(previous, skill, on)); // optimistic: the box flips at once
    else setEnabledIds(toggleSkillIds(previous, skill, on));
    setBusy(true);
    try {
      // re-read right before writing so another tab's change is not overwritten by a stale snapshot
      const field = defaultOn ? "disabled_skills" : "enabled_skills";
      const fresh = workspaceRef ? (await getEffectiveSettings(workspaceRef)).fields[field]?.value : previous;
      const current = Array.isArray(fresh) ? fresh.map(String) : previous;
      await putUserSettings(null, defaultOn ? { disabled_skills: toggleDisabledSkillIds(current, skill, on) } : { enabled_skills: toggleSkillIds(current, skill, on) });
      toast.success(`${skill.name} ${on ? "enabled" : "disabled"} for you`);
      reload();
    } catch (e) {
      if (defaultOn) setDisabledIds(previous); else setEnabledIds(previous); // the write failed: show the truth
      fail(e);
    } finally {
      setBusy(false);
    }
  }, [workspaceRef, enabledIds, disabledIds, reload, fail, toast]);

  const openEditor = useCallback(async (skill: SkillRow | null) => {
    if (!workspaceRef) return;
    setViewing(null);
    if (!skill) { setEditing(null); setDraft(EMPTY); return; }
    try {
      const full = await getSkill(skill.id, workspaceRef);
      setEditing(skill);
      setDraft({ slug: skill.slug, files: full.files });
    } catch (e) {
      fail(e);
    }
  }, [workspaceRef, fail]);

  // read-only: every file of the bundle, for any skill the user can see (?view=<id> deep-links it)
  const openViewer = useCallback(async (skill: SkillRow) => {
    if (!workspaceRef) return;
    try {
      const full = await getSkill(skill.id, workspaceRef);
      setDraft(null); setEditing(null);
      setViewing({ skill, files: full.files });
      if (typeof window !== "undefined") {
        const url = new URL(window.location.href); url.searchParams.set("view", skill.id); window.history.replaceState(null, "", url);
      }
    } catch (e) {
      fail(e);
    }
  }, [workspaceRef, fail]);
  const closeViewer = useCallback(() => {
    setViewing(null);
    if (typeof window !== "undefined") { const url = new URL(window.location.href); url.searchParams.delete("view"); window.history.replaceState(null, "", url); }
  }, []);
  useEffect(() => {
    if (viewing || draft || typeof window === "undefined") return;
    const id = new URL(window.location.href).searchParams.get("view");
    const hit = id ? skills.find((s) => s.id === id) : undefined;
    if (hit) void openViewer(hit);
  }, [skills, viewing, draft, openViewer]);

  // a read-only skill (catalog/repo) becomes an editable personal copy: same files, a fresh slug, created on save
  const openFork = useCallback(async (skill: SkillRow) => {
    if (!workspaceRef) return;
    try {
      const full = await getSkill(skill.id, workspaceRef);
      setViewing(null);
      setEditing(null);
      setDraft({ slug: forkSkillSlug(skill.slug), files: full.files });
      toast.success(`Forking ${skill.name}: edit the copy and save to create your own skill`);
    } catch (e) {
      fail(e);
    }
  }, [workspaceRef, fail, toast]);

  const save = useCallback(async (d: SkillDraft) => {
    if (!workspaceRef) return;
    setBusy(true);
    setError(null);
    try {
      const saved = editing ? await newSkillVersion(editing.id, workspaceRef, d.files) : await createSkill(workspaceRef, d.slug, d.files);
      toast.success(editing ? `Saved ${saved.name} v${saved.version}` : `Created ${saved.name}`);
      setEditing(null);
      setDraft(null);
      reload();
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }, [workspaceRef, editing, reload, fail, toast]);

  // skills the agent wrote on its pod (e.g. with skill-creator) → the library; also automatic at wake + after every turn
  const syncFromAgent = useCallback(async () => {
    if (!workspaceRef) return;
    setBusy(true);
    try {
      const runtime = await ensureAgent(workspaceRef);
      const r = await syncPodSkills(runtime.id);
      const n = r.created.length + r.updated.length;
      if (n === 0 && r.skipped.length === 0) toast.success("Your agent has no new skills");
      else {
        if (n > 0) toast.success(`Synced from your agent: ${[...r.created, ...r.updated].join(", ")}`);
        for (const s of r.skipped) toast.error(`${s.slug}: ${s.reason}`);
      }
      reload();
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }, [workspaceRef, reload, fail, toast]);

  const remove = useCallback(async (skill: SkillRow) => {
    if (!workspaceRef) return;
    setBusy(true);
    try {
      await deprecateSkill(skill.id, workspaceRef);
      toast.success(`Deprecated ${skill.name}`);
      reload();
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }, [workspaceRef, reload, fail, toast]);

  if (!authed) {
    return (
      <AppNav active="agents">
        <Card className="max-w-md mx-auto text-center">
          <CardContent>
            <h1 className="text-xl font-semibold">Sign in to Catalyst</h1>
            <a href={catalystLoginUrl()} className="inline-block mt-4 rounded-md bg-primary text-primary-foreground px-4 py-2 text-sm font-medium">Go to sign in</a>
          </CardContent>
        </Card>
      </AppNav>
    );
  }

  return (
    <AppNav active="agents">
      <AgentsSubnav active="skills" />
      <PageHeader
        title={<span className="inline-flex items-center gap-2"><Puzzle className="h-6 w-6 text-primary" /> Skills</span>}
        description="Agent Skills bundles (SKILL.md + scripts + resources). Enable the ones you want every agent to have; agents can also declare their own."
        actions={
          <>
            <select aria-label="Workspace" className="rounded-md border bg-card px-2 py-1.5 text-sm" value={workspaceRef ?? ""} onChange={(e) => setWorkspaceRef(e.target.value)}>
              {(workspaces ?? []).map((w) => <option key={w} value={w}>{w}</option>)}
            </select>
            <button type="button" onClick={() => void syncFromAgent()} disabled={busy} title="Import skills your agent wrote on its pod (this also happens automatically after every turn)"
                    className="rounded-md border px-3 py-1.5 text-sm disabled:opacity-50" data-testid="sync-skills">Sync from my agent</button>
            <button type="button" onClick={() => void openEditor(null)} className="rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground" data-testid="new-skill">New skill</button>
          </>
        }
      />
      {error && <p className="mb-3 rounded-md border border-status-error/40 bg-status-error/5 px-3 py-2 text-sm text-status-error" data-testid="skills-error">{error}</p>}
      <div className="grid gap-4 lg:grid-cols-[24rem_1fr]">
        <SkillList skills={skills} enabledIds={enabledIds} disabledIds={disabledIds} busy={busy} onToggle={toggle} onEdit={(s) => void openEditor(s)} onDeprecate={remove} onFork={(s) => void openFork(s)} onView={(s) => void openViewer(s)} />
        {draft ? (
          <SkillEditor draft={draft} slugLocked={Boolean(editing)} busy={busy} onChange={setDraft} onSave={save} onCancel={() => { setDraft(null); setEditing(null); }} />
        ) : viewing ? (
          <SkillViewer skill={viewing.skill} files={viewing.files} onClose={closeViewer}
                       onEdit={isSkillEditable(viewing.skill) ? (s) => void openEditor(s) : undefined}
                       onFork={isSkillEditable(viewing.skill) ? undefined : (s) => void openFork(s)} />
        ) : (
          <p className="text-sm text-muted-foreground">Edit one of your skills, fork a catalog skill into a copy you can change, or create a new one.</p>
        )}
      </div>
    </AppNav>
  );
}
