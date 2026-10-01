"use client";

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { ArrowLeft, Bot, GitFork, Pencil, Save, Sparkles, Upload } from "lucide-react";
import { PageHeader, useToast } from "@catalyst/ui";
import { AppNav } from "@/components/app-nav";
import { AgentForm } from "@/components/agents/agent-form";
import { definitionToDraft, draftToPayload, emptyDraft, forkDraft, isDirty, validateDraft, type AgentDraft } from "@/lib/agent-editor";
import {
  createDefinition, definitionName, effectiveDefinitions, getDefinition, listDefinitions, newDefinitionVersion, publishDefinition,
  type AgentDefinition,
} from "@/lib/agents";
import { getMe, getModelsCatalog, getWorkspaces } from "@/lib/api";
import { SessionError, catalystLoginUrl } from "@/lib/session";
import { usePersistentState } from "@/lib/use-persistent-state";

const WORKSPACE_KEY = "foundry.agents.workspace";

export default function AgentEditorPage() {
  return (
    <Suspense fallback={null}>
      <AgentEditor />
    </Suspense>
  );
}

const SCOPE_LABEL = { personal: "mine", workspace: "shared", gallery: "gallery" } as const;

function AgentEditor() {
  const router = useRouter();
  const params = useSearchParams();
  const toast = useToast();
  const editId = params.get("id");
  const forkId = params.get("fork");

  const [workspaces, setWorkspaces] = useState<string[] | null>(null);
  const [workspaceRef, setWorkspaceRef] = usePersistentState<string | null>(WORKSPACE_KEY, null);
  const [me, setMe] = useState<string>("");
  const [aliases, setAliases] = useState<string[] | null>(null);
  const [definitions, setDefinitions] = useState<AgentDefinition[]>([]);
  const [draft, setDraft] = useState<AgentDraft>(emptyDraft());
  const [baseline, setBaseline] = useState<AgentDraft>(emptyDraft()); // what the form was loaded with
  const [editing, setEditing] = useState<AgentDefinition | null>(null);
  const meRef = useRef(me);
  meRef.current = me;
  const [saving, setSaving] = useState(false);
  const [serverError, setServerError] = useState<string | null>(null);
  const [authed, setAuthed] = useState(true);

  const fail = useCallback((e: unknown) => {
    if (e instanceof SessionError) setAuthed(false);
    else setServerError(e instanceof Error ? e.message : String(e));
  }, []);

  useEffect(() => {
    getWorkspaces().then((ws) => setWorkspaces(ws.map((w) => w.name))).catch(fail);
    getMe().then((m) => setMe(String((m as { email?: string }).email ?? "").split("@")[0])).catch(() => {});
    getModelsCatalog().then((c) => setAliases(c.aliases.map((a) => a.alias))).catch(() => setAliases(null));
  }, [fail]);
  useEffect(() => {
    if (!workspaces || workspaces.length === 0) return;
    if (!workspaceRef || !workspaces.includes(workspaceRef)) setWorkspaceRef(workspaces[0]);
  }, [workspaces, workspaceRef, setWorkspaceRef]);

  const reload = useCallback(() => {
    if (!workspaceRef) return;
    listDefinitions(workspaceRef).then((r) => setDefinitions(effectiveDefinitions(r.definitions))).catch(fail);
  }, [workspaceRef, fail]);
  useEffect(reload, [reload]);

  // the URL decides what the form starts from: edit an existing definition, fork one, or a blank
  // personal agent. Only the ids/workspace re-run this — never a late `me` — so typing is never clobbered.
  useEffect(() => {
    if (!workspaceRef) return;
    const id = editId ?? forkId;
    const load = (d: AgentDraft, def: AgentDefinition | null) => { setEditing(def); setDraft(d); setBaseline(d); };
    if (!id) { load(emptyDraft(), null); return; }
    let cancelled = false;
    getDefinition(id, workspaceRef)
      .then((def) => {
        if (cancelled) return;
        if (editId) load(definitionToDraft(def), def);
        else load(forkDraft(def, meRef.current || "copy"), null);
      })
      .catch((e) => { if (!cancelled) fail(e); });
    return () => { cancelled = true; };
  }, [editId, forkId, workspaceRef, fail]);

  const errors = useMemo(() => validateDraft(draft, aliases), [draft, aliases]);
  const valid = Object.keys(errors).length === 0;
  const dirty = isDirty(draft, baseline);

  /** Persist the draft: a new personal definition, or a new version of the one being edited. */
  const persist = async (): Promise<AgentDefinition | null> => {
    if (!workspaceRef || !valid) return null;
    const payload = draftToPayload(draft);
    const saved = editing
      ? await newDefinitionVersion(editing.id, workspaceRef, { frontmatter: payload.frontmatter, system_prompt: payload.system_prompt })
      : await createDefinition(workspaceRef, payload);
    setEditing(saved);                 // header/version/labels follow the saved row
    setBaseline(draft);                // the form is clean again
    if (!editing) router.replace(`/agents/editor?id=${encodeURIComponent(saved.id)}`);
    reload();
    return saved;
  };

  const save = async () => {
    setSaving(true);
    setServerError(null);
    try {
      const saved = await persist();
      if (saved) toast.success(editing ? `Saved ${definitionName(saved)} v${saved.version}` : `Created ${definitionName(saved)}`);
    } catch (e) {
      fail(e);
    } finally {
      setSaving(false);
    }
  };

  /** Publishing shares the LATEST SAVED version: unsaved edits are saved first so what you see is what ships. */
  const publish = async () => {
    if (!workspaceRef || !editing) return;
    setSaving(true);
    setServerError(null);
    try {
      const current = dirty ? await persist() : editing;
      if (!current) return;
      const shared = await publishDefinition(current.id, workspaceRef);
      toast.success(`Published ${definitionName(shared)} to ${workspaceRef} (v${shared.version})`);
      reload();
    } catch (e) {
      fail(e);
    } finally {
      setSaving(false);
    }
  };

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

  const canPublish = Boolean(editing && editing.scope === "personal");
  const sidebar = (
    <div className="space-y-4" data-testid="editor-rail">
      <a href="/agents" className="flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground"><ArrowLeft className="h-4 w-4" /> Back to Agents</a>
      <div>
        <label className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">Workspace</label>
        <select aria-label="Workspace" className="mt-1 w-full rounded-md border bg-card px-2 py-1.5 text-sm" value={workspaceRef ?? ""} onChange={(e) => setWorkspaceRef(e.target.value)}>
          {(workspaces ?? []).map((w) => <option key={w} value={w}>{w}</option>)}
        </select>
      </div>
      <a href="/agents/editor" className="flex items-center gap-1.5 rounded-md border px-2 py-1.5 text-sm hover:bg-secondary/60"><Sparkles className="h-4 w-4 text-primary" /> New personal agent</a>
      {(["gallery", "workspace", "personal"] as const).map((scope) => {
        const items = definitions.filter((d) => d.scope === scope);
        if (items.length === 0) return null;
        return (
          <section key={scope}>
            <h2 className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">{scope === "gallery" ? "Gallery" : scope === "workspace" ? "Shared in workspace" : "My agents"}</h2>
            <ul className="mt-1 space-y-0.5">
              {items.map((d) => (
                <li key={d.id} className="flex items-center gap-1 rounded-md px-2 py-1 text-sm" data-testid={`def-${scope}`} data-slug={d.slug}>
                  <Bot className="h-3.5 w-3.5 shrink-0 text-primary" />
                  <span className="truncate">{definitionName(d)}</span>
                  <span className="ml-auto text-[10px] uppercase tracking-wider text-muted-foreground">v{d.version}</span>
                  {scope === "personal" ? (
                    <a href={`/agents/editor?id=${encodeURIComponent(d.id)}`} title="Edit" aria-label={`Edit ${definitionName(d)}`} className="rounded p-0.5 hover:bg-secondary"><Pencil className="h-3.5 w-3.5" /></a>
                  ) : (
                    <a href={`/agents/editor?fork=${encodeURIComponent(d.id)}`} title="Fork into my agents" aria-label={`Fork ${definitionName(d)}`} className="rounded p-0.5 hover:bg-secondary"><GitFork className="h-3.5 w-3.5" /></a>
                  )}
                </li>
              ))}
            </ul>
          </section>
        );
      })}
    </div>
  );

  return (
    <AppNav active="agents" sidebar={sidebar}>
      <PageHeader
        title={editing ? `Edit ${definitionName(editing)}` : forkId ? "Fork into a personal agent" : "New personal agent"}
        description={editing ? `${SCOPE_LABEL[editing.scope]} · v${editing.version} · saving creates v${editing.version + 1}; sessions keep the version they started with` : "Markdown + frontmatter under the hood: the body is the system prompt."}
        actions={
          <>
            {canPublish && (
              <button type="button" onClick={publish} disabled={saving || !valid} title={dirty ? "Saves your edits as a new version, then publishes it" : "Publishes the latest saved version"}
                className="inline-flex items-center gap-1 rounded-md border px-3 py-1.5 text-sm hover:bg-secondary disabled:opacity-50" data-testid="publish">
                <Upload className="h-4 w-4" /> {dirty ? "Save & publish" : "Publish"} to {workspaceRef}
              </button>
            )}
            <button type="button" onClick={save} disabled={saving || !valid || (Boolean(editing) && !dirty)} className="inline-flex items-center gap-1 rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground disabled:opacity-50" data-testid="save">
              <Save className="h-4 w-4" /> {editing ? "Save new version" : "Create"}
            </button>
          </>
        }
      />
      {serverError && <p className="mb-3 rounded-md border border-status-error/40 bg-status-error/5 px-3 py-2 text-sm text-status-error" data-testid="server-error">{serverError}</p>}
      <AgentForm draft={draft} errors={errors} aliases={aliases} onChange={setDraft} slugLocked={Boolean(editing)} />
    </AppNav>
  );
}
