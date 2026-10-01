"use client";

import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { AppNav } from "@/components/app-nav";
import { AgentsRail } from "@/components/agents/agents-rail";
import { ArtifactPanel } from "@/components/agents/artifact-panel";
import { SessionView } from "@/components/agents/session-view";
import {
  createSession, ensureAgent, getSession, listDefinitions, listSessions, searchSessions, turnPath,
  type AgentDefinition, type AgentRuntime, type AgentSession,
} from "@/lib/agents";
import { getWorkspaces } from "@/lib/api";
import { SessionError, catalystLoginUrl } from "@/lib/session";
import { historyToEntries } from "@/lib/turn-reducer";
import { usePersistentState } from "@/lib/use-persistent-state";
import { useTurnStream } from "@/lib/use-turn-stream";

const WORKSPACE_KEY = "foundry.agents.workspace";

export default function AgentsPage() {
  return (
    <Suspense fallback={null}>
      <AgentsSection />
    </Suspense>
  );
}

function AgentsSection() {
  const router = useRouter();
  const params = useSearchParams();
  const selectedSessionId = params.get("session");

  const [workspaces, setWorkspaces] = useState<string[]>([]);
  const [workspaceRef, setWorkspaceRef] = usePersistentState<string | null>(WORKSPACE_KEY, null);
  const [agent, setAgent] = useState<AgentRuntime | null>(null);
  const [agentStatus, setAgentStatus] = useState<string | undefined>(undefined);
  const [definitions, setDefinitions] = useState<AgentDefinition[]>([]);
  const [sessions, setSessions] = useState<AgentSession[]>([]);
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(false);
  const [sessionLoading, setSessionLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [authed, setAuthed] = useState(true);

  const path = useMemo(() => (agent && selectedSessionId ? turnPath(agent.id, selectedSessionId) : null), [agent, selectedSessionId]);
  const { state, send, reset } = useTurnStream(path);

  const fail = useCallback((e: unknown) => {
    if (e instanceof SessionError) setAuthed(false);
    else setError(e instanceof Error ? e.message : String(e));
  }, []);

  // 1. workspaces the user belongs to (pick the first when nothing is remembered)
  useEffect(() => {
    getWorkspaces()
      .then((ws) => {
        const names = ws.map((w) => w.name);
        setWorkspaces(names);
        if (!workspaceRef && names.length > 0) setWorkspaceRef(names[0]);
      })
      .catch(fail);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- run once; the remembered workspace is read after mount
  }, []);

  // 2. the workspace selects the pod (one per user+workspace) and the effective agent set
  useEffect(() => {
    if (!workspaceRef) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    setAgent(null);
    setSessions([]);
    Promise.all([ensureAgent(workspaceRef), listDefinitions(workspaceRef)])
      .then(([rt, defs]) => {
        if (cancelled) return;
        setAgent(rt);
        setAgentStatus(rt.status);
        setDefinitions(defs.definitions);
      })
      .catch((e) => { if (!cancelled) fail(e); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [workspaceRef, fail]);

  // 3. sessions (list or search) come from Postgres and never wake the pod
  const refreshSessions = useCallback(() => {
    if (!agent) return;
    const q = query.trim();
    (q ? searchSessions(agent.id, q) : listSessions(agent.id))
      .then((r) => { setSessions(r.sessions); setAgentStatus(r.agent_status); })
      .catch(fail);
  }, [agent, query, fail]);
  useEffect(refreshSessions, [refreshSessions]);

  // 4. opening a session seeds the transcript from the record
  useEffect(() => {
    if (!agent || !selectedSessionId) { reset([]); return; }
    let cancelled = false;
    setSessionLoading(true);
    getSession(agent.id, selectedSessionId)
      .then((d) => { if (!cancelled) reset(historyToEntries(d.messages)); })
      .catch((e) => { if (!cancelled) fail(e); })
      .finally(() => { if (!cancelled) setSessionLoading(false); });
    return () => { cancelled = true; };
  }, [agent, selectedSessionId, reset, fail]);

  const openSession = useCallback((id: string) => {
    router.replace(`/agents?session=${encodeURIComponent(id)}`);
  }, [router]);

  const newSession = useCallback(async () => {
    if (!agent) return;
    try {
      const s = await createSession(agent.id);
      setSessions((prev) => [s, ...prev]);
      openSession(s.id);
    } catch (e) {
      fail(e);
    }
  }, [agent, openSession, fail]);

  const onSend = useCallback(async (message: string) => {
    setError(null);
    await send(message);
    refreshSessions(); // titles, last_turn_at and the pod status (awake now) come from the record
  }, [send, refreshSessions]);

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

  const rail = (
    <AgentsRail
      workspaces={workspaces}
      workspaceRef={workspaceRef}
      onWorkspace={(ref) => { setWorkspaceRef(ref); router.replace("/agents"); }}
      agent={agent}
      agentStatus={agentStatus}
      definitions={definitions}
      sessions={sessions}
      selectedSessionId={selectedSessionId}
      onSelectSession={openSession}
      onNewSession={newSession}
      query={query}
      onQuery={setQuery}
      loading={loading}
      error={error}
    />
  );

  return (
    <AppNav active="agents" sidebar={rail}>
      <div className="flex h-[calc(100vh-7rem)] gap-4">
        <section className="min-w-0 flex-1">
          <SessionView agent={agent} agentStatus={agentStatus} sessionId={selectedSessionId} state={state} loading={sessionLoading} onSend={onSend} />
        </section>
        <ArtifactPanel />
      </div>
    </AppNav>
  );
}
