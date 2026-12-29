"use client";

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Card, CardContent } from "@catalyst/ui";
import { AppNav } from "@/components/app-nav";
import { AgentsRail } from "@/components/agents/agents-rail";
import { AgentsSubnav } from "@/components/agents/agents-subnav";
import { ArtifactPanel, type ArtifactItem } from "@/components/agents/artifact-panel";
import { AgentThread } from "@/components/agents/thread";
import { SessionView } from "@/components/agents/session-view";
import type { ApprovalArgs } from "@/lib/thread-model";
import { recordToThreadMessages } from "@/lib/thread-model";
import type { ThreadMessageLike } from "@assistant-ui/react";
import type { ArtifactKind, Entry } from "@/lib/turn-reducer";
import {
  createSession, effectiveDefinitions, ensureAgent, fetchArtifactBody, forkSession, getSession, isSessionId, listArtifacts, listDefinitions, listSessions, lookupAgent, matchSessions, respond, searchSessions, turnPath,
  type AgentDefinition, type AgentRuntime, type AgentSession, type SearchHit,
} from "@/lib/agents";
import { getWorkspaces } from "@/lib/api";
import { SessionError, catalystLoginUrl } from "@/lib/session";
import { usePersistentState } from "@/lib/use-persistent-state";

const WORKSPACE_KEY = "foundry.agents.workspace";
const SEARCH_DEBOUNCE_MS = 250;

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
  const rawSession = params.get("session");
  // only compute-minted ids reach a request path (a crafted link must not become a traversal)
  const selectedSessionId = isSessionId(rawSession) ? rawSession : null;

  const [workspaces, setWorkspaces] = useState<string[] | null>(null);
  const [workspaceRef, setWorkspaceRef] = usePersistentState<string | null>(WORKSPACE_KEY, null);
  const [agent, setAgent] = useState<AgentRuntime | null>(null);
  const [agentStatus, setAgentStatus] = useState<string | undefined>(undefined);
  const [definitions, setDefinitions] = useState<AgentDefinition[]>([]);
  const [sessions, setSessions] = useState<AgentSession[]>([]);
  const [hits, setHits] = useState<SearchHit[] | null>(null); // null = not searching
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(false);
  const [sessionLoading, setSessionLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [authed, setAuthed] = useState(true);

  const path = useMemo(() => (agent && selectedSessionId ? turnPath(agent.id, selectedSessionId) : null), [agent, selectedSessionId]);
  // the record snapshot is pinned to the path it was loaded for, so a session switch never
  // mounts the thread with the previous session's messages
  const [loaded, setLoaded] = useState<{ path: string; messages: ThreadMessageLike[] } | null>(null);
  const initialMessages = loaded && loaded.path === path ? loaded.messages : null;
  const [artifacts, setArtifacts] = useState<ArtifactItem[]>([]);
  const [selectedArtifact, setSelectedArtifact] = useState<string | null>(null);

  const fail = useCallback((e: unknown) => {
    if (e instanceof SessionError) setAuthed(false);
    else setError(e instanceof Error ? e.message : String(e));
  }, []);

  // 1. workspaces the user belongs to
  useEffect(() => {
    getWorkspaces().then((ws) => setWorkspaces(ws.map((w) => w.name))).catch(fail);
  }, [fail]);

  // 1b. the remembered workspace is hydrated after mount; once the list is known,
  // keep it when it is still a membership, otherwise fall back to the first one.
  useEffect(() => {
    if (!workspaces || workspaces.length === 0) return;
    if (!workspaceRef || !workspaces.includes(workspaceRef)) setWorkspaceRef(workspaces[0]);
  }, [workspaces, workspaceRef, setWorkspaceRef]);

  // 2. the workspace selects the pod (one per user+workspace, READ-ONLY lookup: opening
  // the page never provisions) and the effective agent set
  useEffect(() => {
    if (!workspaceRef) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    setAgent(null);
    setAgentStatus(undefined);
    setSessions([]);
    Promise.all([lookupAgent(workspaceRef), listDefinitions(workspaceRef)])
      .then(([rt, defs]) => {
        if (cancelled) return;
        setAgent(rt);
        setAgentStatus(rt?.status);
        setDefinitions(effectiveDefinitions(defs.definitions));
      })
      .catch((e) => { if (!cancelled) fail(e); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [workspaceRef, fail]);

  // 3. sessions come from Postgres and never wake the pod. Requests are sequenced so a
  // slow older reply can never overwrite a newer list.
  const listSeq = useRef(0);
  const refreshSessions = useCallback(() => {
    if (!agent) return;
    const seq = ++listSeq.current;
    listSessions(agent.id)
      .then((r) => {
        if (seq !== listSeq.current) return;
        setSessions(r.sessions);
        setAgentStatus(r.agent_status);
        setError(null); // a transient failure (e.g. offline) clears on the next good refresh
      })
      .catch((e) => { if (seq === listSeq.current) fail(e); });
  }, [agent, fail]);
  useEffect(refreshSessions, [refreshSessions]);

  // 3b. full-text search (message hits → their sessions), debounced and sequenced
  const searchSeq = useRef(0);
  useEffect(() => {
    const q = query.trim();
    if (!agent || !q) { setHits(null); return; }
    const seq = ++searchSeq.current;
    const timer = setTimeout(() => {
      searchSessions(agent.id, q)
        .then((h) => { if (seq === searchSeq.current) { setHits(h); setError(null); } })
        .catch((e) => { if (seq === searchSeq.current) fail(e); });
    }, SEARCH_DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [agent, query, fail]);
  const shownSessions = useMemo(() => (hits === null ? sessions : matchSessions(sessions, hits)), [sessions, hits]);

  /** The pod is created (not woken) only from an explicit action. */
  const agentForAction = useCallback(async (): Promise<AgentRuntime | null> => {
    if (agent) return agent;
    if (!workspaceRef) return null;
    const rt = await ensureAgent(workspaceRef);
    setAgent(rt);
    setAgentStatus(rt.status);
    return rt;
  }, [agent, workspaceRef]);

  // 4. opening a session seeds the thread from the record (the pod is never asked)
  useEffect(() => {
    if (!agent || !selectedSessionId || !path) { setLoaded(null); return; }
    let cancelled = false;
    setSessionLoading(true);
    getSession(agent.id, selectedSessionId)
      .then((d) => { if (!cancelled) setLoaded({ path, messages: recordToThreadMessages(d.messages) }); })
      .catch((e) => { if (!cancelled) fail(e); })
      .finally(() => { if (!cancelled) setSessionLoading(false); });
    return () => { cancelled = true; };
  }, [agent, selectedSessionId, path, fail]);

  // 4b. the session's artifacts (metadata from the record; bodies fetched on demand)
  useEffect(() => {
    setArtifacts([]);
    setSelectedArtifact(null);
    if (!agent || !selectedSessionId) return;
    let cancelled = false;
    listArtifacts(agent.id, selectedSessionId)
      .then((rows) => {
        if (cancelled) return;
        setArtifacts(rows.map((r) => ({ id: r.message_id, kind: r.kind as ArtifactKind, title: r.title, bytes: r.bytes, language: r.language ?? undefined, createdAt: r.created_at })));
      })
      .catch((e) => { if (!cancelled) fail(e); });
    return () => { cancelled = true; };
  }, [agent, selectedSessionId, fail]);

  const onArtifact = useCallback((a: Extract<Entry, { kind: "artifact" }>) => {
    setArtifacts((prev) => prev.some((x) => x.id === a.id) ? prev : [...prev, { id: a.id, kind: a.artifactKind, title: a.title, bytes: a.bytes, language: a.language, content: a.content }]);
    setSelectedArtifact(a.id); // a fresh artifact opens itself
  }, []);

  const loadArtifactBody = useCallback(async (id: string) => {
    if (!agent || !selectedSessionId) throw new Error("no open session");
    return fetchArtifactBody(agent.id, selectedSessionId, id);
  }, [agent, selectedSessionId]);

  const pollSession = useCallback(async () => {
    if (!agent || !selectedSessionId) return [];
    return (await getSession(agent.id, selectedSessionId)).messages;
  }, [agent, selectedSessionId]);

  const respondApproval = useCallback(async (a: ApprovalArgs, d: { decision: "allow" | "deny"; remember?: { scope: "user" } }) => {
    if (!agent || !selectedSessionId) throw new Error("no open session to answer");
    if (!a.args_hash) throw new Error("this approval has no recorded args hash yet; wait a moment and retry");
    await respond(agent.id, selectedSessionId, { type: "approval", approval_id: a.approval_id, decision: d.decision, args_hash: a.args_hash, ...(d.remember ? { remember: d.remember } : {}) });
  }, [agent, selectedSessionId]);

  const steer = useCallback(async (message: string) => {
    if (!agent || !selectedSessionId) throw new Error("no open session to steer");
    await respond(agent.id, selectedSessionId, { type: "steer", message });
  }, [agent, selectedSessionId]);

  const openSession = useCallback((id: string) => {
    router.replace(`/agents?session=${encodeURIComponent(id)}`);
  }, [router]);

  const startSession = useCallback(async (agentSpec: Record<string, unknown> = {}) => {
    try {
      const rt = await agentForAction();
      if (!rt) return;
      const s = await createSession(rt.id, agentSpec);
      setSessions((prev) => [s, ...prev]);
      openSession(s.id);
    } catch (e) {
      fail(e);
    }
  }, [agentForAction, openSession, fail]);
  const newSession = useCallback(() => startSession(), [startSession]);
  const onFork = useCallback(async (messageId: string) => {
    if (!agent || !selectedSessionId) return;
    try {
      const child = await forkSession(agent.id, selectedSessionId, messageId);
      setSessions((prev) => [child, ...prev]);
      openSession(child.id);
    } catch (e) {
      fail(e);
    }
  }, [agent, selectedSessionId, openSession, fail]);
  const useDefinition = useCallback((d: AgentDefinition) => startSession({ definition_id: d.id }), [startSession]);

  // titles, last_turn_at and the pod status (awake now) come from the record after each turn
  const onTurnEnd = useCallback(() => refreshSessions(), [refreshSessions]);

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

  const rail = (
    <AgentsRail
      workspaces={workspaces ?? []}
      workspaceRef={workspaceRef}
      onWorkspace={(ref) => { setWorkspaceRef(ref); router.replace("/agents"); }}
      agent={agent}
      agentStatus={agentStatus}
      definitions={definitions}
      sessions={shownSessions}
      selectedSessionId={selectedSessionId}
      onSelectSession={openSession}
      onNewSession={newSession}
      onUseDefinition={useDefinition}
      canStart={Boolean(workspaceRef)}
      query={query}
      onQuery={setQuery}
      loading={loading}
      error={error}
    />
  );

  return (
    <AppNav active="agents" sidebar={rail}>
      <AgentsSubnav active="chat" />
      <div className="flex h-[calc(100vh-10.5rem)] gap-4">
        <section className="min-w-0 flex-1">
          {path && initialMessages ? (
            <AgentThread key={path} turnPath={path} initialMessages={initialMessages} agentStatus={agentStatus}
                         pollSession={pollSession} respondApproval={respondApproval} steer={steer} onTurnEnd={onTurnEnd}
                         onArtifact={onArtifact} onOpenArtifact={setSelectedArtifact} onFork={onFork} />
          ) : (
            <SessionView agent={agent} sessionId={selectedSessionId} loading={sessionLoading} />
          )}
        </section>
        <ArtifactPanel artifacts={artifacts} selectedId={selectedArtifact} onSelect={setSelectedArtifact} loadBody={loadArtifactBody} />
      </div>
    </AppNav>
  );
}
