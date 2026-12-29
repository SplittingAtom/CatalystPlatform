"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { Brain, Plus } from "lucide-react";
import { AgentsSubnav } from "@/components/agents/agents-subnav";
import { Card, CardAction, CardContent, CardHeader, CardTitle, PageHeader, useToast } from "@catalyst/ui";
import { AppNav } from "@/components/app-nav";
import { MAX_INDEX_LINES, MEMORY_INDEX_PATH, indexCapMessage, indexLineCount, isTopicPath, listMemory, putMemory, type MemoryFileView } from "@/lib/agents";
import { getWorkspaces } from "@/lib/api";
import { SessionError, catalystLoginUrl } from "@/lib/session";
import { usePersistentState } from "@/lib/use-persistent-state";

const WORKSPACE_KEY = "foundry.agents.workspace";
const EMPTY_INDEX = "# Memory\n\n";

export default function AgentMemoryPage() {
  const toast = useToast();
  const [workspaces, setWorkspaces] = useState<string[] | null>(null);
  const [workspaceRef, setWorkspaceRef] = usePersistentState<string | null>(WORKSPACE_KEY, null);
  const [files, setFiles] = useState<MemoryFileView[]>([]);
  const [selected, setSelected] = useState<string>(MEMORY_INDEX_PATH);
  const [draft, setDraft] = useState<string>("");
  const [newTopic, setNewTopic] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const [loaded, setLoaded] = useState(false);  // never offer Save before the listing (and its versions) arrived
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

  const reload = useCallback((keepDraft = false) => {
    if (!workspaceRef) return;
    setError(null);
    listMemory(workspaceRef).then((l) => {
      setFiles(l.files);
      setLoaded(true);
      if (!keepDraft) {
        const cur = l.files.find((f) => f.path === selected);
        setDraft(cur?.content ?? (selected === MEMORY_INDEX_PATH ? EMPTY_INDEX : ""));
      }
    }).catch(fail);
  }, [workspaceRef, selected, fail]);
  useEffect(() => { reload(); }, [reload]);

  const paths = useMemo(() => [MEMORY_INDEX_PATH, ...files.map((f) => f.path).filter((p) => p !== MEMORY_INDEX_PATH)], [files]);
  const current = files.find((f) => f.path === selected);
  const unreadable = Boolean(current && current.content == null);  // never offer an empty draft over a body we could not read
  const capWarning = indexCapMessage(selected, draft);
  const dirty = loaded && !unreadable && draft !== (current?.content ?? (selected === MEMORY_INDEX_PATH ? EMPTY_INDEX : ""));

  const open = (path: string) => {
    setSelected(path);
    const f = files.find((x) => x.path === path);
    setDraft(f?.content ?? (path === MEMORY_INDEX_PATH ? EMPTY_INDEX : ""));
    setError(null);
  };

  const save = useCallback(async () => {
    if (!workspaceRef) return;
    setBusy(true); setError(null);
    try {
      const saved = await putMemory(selected, workspaceRef, draft, current?.version ?? 0);
      toast.success(`Saved ${selected} v${saved.version}${saved.pushed_to_pod ? " (pushed to your agent)" : " (your agent gets it at its next wake)"}`);
      reload(true);
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }, [workspaceRef, selected, draft, reload, fail, toast]);

  const addTopic = () => {
    const name = newTopic.trim().replace(/\.md$/, "");
    const path = `topics/${name}.md`;
    if (!name || !isTopicPath(path)) { setError("topic names use letters, digits, '.', '_' and '-'"); return; }
    setNewTopic("");
    setSelected(path);
    setDraft(`---\ntype: project\ntitle: ${name}\n---\n\n`);
    setError(null);
  };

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
      <AgentsSubnav active="memory" />
      <PageHeader
        title={<span className="inline-flex items-center gap-2"><Brain className="h-6 w-6 text-primary" /> Memory</span>}
        description={`What your agents remember about you in this workspace: a MEMORY.md index (at most ${MAX_INDEX_LINES} lines) plus topic files. Agents add notes with the remember tool after you approve; edits here reach them at the next wake.`}
        actions={
          <select aria-label="Workspace" className="rounded-md border bg-card px-2 py-1.5 text-sm" value={workspaceRef ?? ""} onChange={(e) => setWorkspaceRef(e.target.value)}>
            {(workspaces ?? []).map((w) => <option key={w} value={w}>{w}</option>)}
          </select>
        }
      />
      {error && <p className="mb-3 rounded-md border border-status-error/40 bg-status-error/5 px-3 py-2 text-sm text-status-error" data-testid="memory-error">{error}</p>}
      <div className="grid gap-4 lg:grid-cols-[18rem_1fr]">
        <div className="space-y-2">
          <ul className="space-y-1" data-testid="memory-files">
            {paths.map((p) => {
              const f = files.find((x) => x.path === p);
              return (
                <li key={p}>
                  <button type="button" onClick={() => open(p)} aria-label={`Open ${p}`} aria-current={p === selected ? "true" : undefined}
                    className={`w-full rounded-md border px-2 py-1.5 text-left text-sm ${p === selected ? "bg-primary/10 border-primary" : "bg-card"}`}>
                    <span className="font-mono text-xs">{p}</span>
                    <span className="block text-[10px] uppercase tracking-wider text-muted-foreground">{f ? `v${f.version} · ${f.updated_by}` : "not saved yet"}</span>
                  </button>
                </li>
              );
            })}
          </ul>
          <form className="flex gap-1" onSubmit={(e) => { e.preventDefault(); addTopic(); }}>
            <input aria-label="New topic name" placeholder="new-topic" className="min-w-0 flex-1 rounded-md border bg-card px-2 py-1 text-sm" value={newTopic} onChange={(e) => setNewTopic(e.target.value)} />
            <button type="submit" className="inline-flex items-center gap-1 rounded-md border px-2 py-1 text-sm" data-testid="new-topic"><Plus className="h-3.5 w-3.5" /> Topic</button>
          </form>
        </div>
        <section aria-label={`Edit ${selected}`}>
          <Card>
            <CardHeader>
              <CardTitle><h2 className="font-mono text-sm font-semibold">{selected}</h2></CardTitle>
              {selected === MEMORY_INDEX_PATH && (
                <CardAction>
                  <span className={`text-xs ${capWarning ? "text-status-error" : "text-muted-foreground"}`} data-testid="index-lines">{indexLineCount(draft)} / {MAX_INDEX_LINES} lines</span>
                </CardAction>
              )}
            </CardHeader>
            <CardContent className="space-y-2">
              <textarea aria-label={`Content of ${selected}`} disabled={unreadable || !loaded} data-loaded={loaded ? "true" : "false"} className="h-[28rem] w-full resize-y rounded-md border bg-background p-2 font-mono text-xs disabled:opacity-60" value={draft} onChange={(e) => setDraft(e.target.value)} spellCheck={false} />
              {capWarning && <p className="text-xs text-status-error" data-testid="index-cap">{capWarning}</p>}
              {unreadable && <p className="text-xs text-status-error">This file's body could not be read right now; editing is disabled so nothing is overwritten.</p>}
              <div className="flex gap-2">
                <button type="button" disabled={busy || !dirty} onClick={() => void save()} className="rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground disabled:opacity-60" data-testid="save-memory">Save</button>
                <button type="button" disabled={busy || !dirty} onClick={() => open(selected)} className="rounded-md border px-3 py-1.5 text-sm">Discard</button>
              </div>
            </CardContent>
          </Card>
        </section>
      </div>
    </AppNav>
  );
}
