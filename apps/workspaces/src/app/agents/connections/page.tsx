"use client";

import { useCallback, useEffect, useState } from "react";
import { Plug } from "lucide-react";
import { AgentsSubnav } from "@/components/agents/agents-subnav";
import { Card, CardContent, CardHeader, CardTitle, PageHeader, useToast } from "@catalyst/ui";
import { AppNav } from "@/components/app-nav";
import { ConnectionList } from "@/components/agents/connection-list";
import { ConsentPanel } from "@/components/agents/consent-panel";
import { RegisterServerForm, type RegisterServerDraft } from "@/components/agents/register-server-form";
import {
  PENDING_OAUTH_KEY, connectMcpApiKey, consentMcp, deleteMcpRegistration, getEffectiveSettings, listMcpConnections, listMcpRegistrations,
  putUserSettings, recheckMcp, registerMcpServer, revokeMcp, startMcpOAuth, toggleConnectionIds,
  type McpConsent, type McpRegistration,
} from "@/lib/agents";
import { getWorkspaces } from "@/lib/api";
import { SessionError, catalystLoginUrl } from "@/lib/session";
import { usePersistentState } from "@/lib/use-persistent-state";

const WORKSPACE_KEY = "foundry.agents.workspace";

interface Review { registration: McpRegistration; connectionId: string; consent: McpConsent }

export default function AgentConnectionsPage() {
  const toast = useToast();
  const [workspaces, setWorkspaces] = useState<string[] | null>(null);
  const [workspaceRef, setWorkspaceRef] = usePersistentState<string | null>(WORKSPACE_KEY, null);
  const [rows, setRows] = useState<McpRegistration[]>([]);
  const [enabledIds, setEnabledIds] = useState<string[]>([]);
  const [registering, setRegistering] = useState(false);
  const [keyFor, setKeyFor] = useState<McpRegistration | null>(null);
  const [apiKey, setApiKey] = useState("");
  const [keyHeader, setKeyHeader] = useState<"Authorization" | "X-API-Key">("Authorization");
  const [review, setReview] = useState<Review | null>(null);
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
    Promise.all([listMcpRegistrations(workspaceRef), getEffectiveSettings(workspaceRef)])
      .then(([regs, eff]) => {
        setRows(regs);
        const v = eff.fields.enabled_connections?.value;
        setEnabledIds(Array.isArray(v) ? v.map(String) : []);
      })
      .catch(fail);
  }, [workspaceRef, fail]);
  useEffect(reload, [reload]);

  // Authorization lives on compute (author / workspace admin / super-admin): the UI offers the actions and surfaces a 403.
  const canShare = true;
  const canManage = useCallback((_r: McpRegistration) => true, []);

  const run = useCallback(async (work: () => Promise<void>) => {
    setBusy(true); setError(null);
    try { await work(); } catch (e) { fail(e); } finally { setBusy(false); }
  }, [fail]);

  const register = useCallback((d: RegisterServerDraft) => run(async () => {
    if (!workspaceRef) return;
    const r = await registerMcpServer(workspaceRef, d);
    toast.success(`Registered ${r.name}`);
    setRegistering(false);
    reload();
  }), [workspaceRef, run, reload, toast]);

  const connect = useCallback((r: McpRegistration) => {
    if (!workspaceRef) return;
    if (r.auth_kind === "oauth") {
      void run(async () => {
        const start = await startMcpOAuth(r.id, workspaceRef);
        try { sessionStorage.setItem(PENDING_OAUTH_KEY, JSON.stringify({ registration_id: r.id, workspace_ref: workspaceRef, state: start.state, name: r.name })); } catch { /* storage unavailable: the callback page will say so */ }
        window.location.assign(start.authorize_url);
      });
      return;
    }
    setKeyFor(r); setApiKey(""); setKeyHeader("Authorization");
  }, [workspaceRef, run]);

  const submitKey = useCallback(() => run(async () => {
    if (!workspaceRef || !keyFor) return;
    const reply = await connectMcpApiKey(keyFor.id, workspaceRef, apiKey, keyHeader);
    setApiKey("");
    setReview({ registration: keyFor, connectionId: reply.connection.id, consent: reply.consent });
    setKeyFor(null);
    toast.success(`Connected to ${keyFor.name} — review its tools`);
    reload();
  }), [workspaceRef, keyFor, apiKey, keyHeader, run, reload, toast]);

  const openReview = useCallback((r: McpRegistration) => run(async () => {
    if (!workspaceRef || !r.connection) return;
    const views = await listMcpConnections(workspaceRef);
    const v = views.find((c) => c.id === r.connection?.id);
    if (!v) throw new Error("connection not found");
    setReview({ registration: r, connectionId: v.id, consent: v.consent });
  }), [workspaceRef, run]);

  const allow = useCallback((toolsHash: string, exposed: string[]) => run(async () => {
    if (!workspaceRef || !review) return;
    await consentMcp(review.connectionId, workspaceRef, toolsHash, exposed);
    toast.success(`${exposed.length} tool${exposed.length === 1 ? "" : "s"} from ${review.registration.name} allowed`);
    setReview(null);
    reload();
  }), [workspaceRef, review, run, reload, toast]);

  const toggle = useCallback((r: McpRegistration, on: boolean) => {
    if (!workspaceRef || !r.connection) return;
    const previous = enabledIds;
    const known = rows.flatMap((x) => (x.connection ? [x.connection.id] : []));
    const next = toggleConnectionIds(previous, r.connection.id, on, known);
    setEnabledIds(next);
    void run(async () => {
      try {
        await putUserSettings(workspaceRef, { enabled_connections: next });
        toast.success(`${r.name} ${on ? "enabled" : "disabled"} for your agents (applies at the next wake)`);
      } catch (e) { setEnabledIds(previous); throw e; }
      reload();
    });
  }, [workspaceRef, enabledIds, rows, run, reload, toast]);

  const recheck = useCallback((r: McpRegistration) => run(async () => {
    if (!workspaceRef || !r.connection) return;
    const reply = await recheckMcp(r.connection.id, workspaceRef);
    if (reply.changed) { toast.toast(`${r.name} changed its tools — review before they are exposed again`); setReview({ registration: r, connectionId: reply.connection.id, consent: reply.consent }); }
    else toast.success(`${r.name}: tool list unchanged`);
    reload();
  }), [workspaceRef, run, reload, toast]);

  const revoke = useCallback((r: McpRegistration) => run(async () => {
    if (!workspaceRef || !r.connection) return;
    await revokeMcp(r.connection.id, workspaceRef);
    toast.success(`Disconnected from ${r.name}`);
    reload();
  }), [workspaceRef, run, reload, toast]);

  const remove = useCallback((r: McpRegistration) => run(async () => {
    if (!workspaceRef) return;
    await deleteMcpRegistration(r.id, workspaceRef);
    toast.success(`Removed ${r.name}`);
    reload();
  }), [workspaceRef, run, reload, toast]);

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
      <AgentsSubnav active="connections" />
      <PageHeader
        title={<span className="inline-flex items-center gap-2"><Plug className="h-6 w-6 text-primary" /> MCP connections</span>}
        description="Remote MCP servers your agents can use. Register a server once, connect with your own credential, choose which tools to expose, then enable it for your agents."
        actions={
          <>
            <select aria-label="Workspace" className="rounded-md border bg-card px-2 py-1.5 text-sm" value={workspaceRef ?? ""} onChange={(e) => setWorkspaceRef(e.target.value)}>
              {(workspaces ?? []).map((w) => <option key={w} value={w}>{w}</option>)}
            </select>
            <button type="button" onClick={() => setRegistering(true)} className="rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground" data-testid="register-server">Register server</button>
          </>
        }
      />
      {error && <p className="mb-3 rounded-md border border-status-error/40 bg-status-error/5 px-3 py-2 text-sm text-status-error" data-testid="connections-error">{error}</p>}
      <div className="grid gap-4 lg:grid-cols-[26rem_1fr]">
        <ConnectionList registrations={rows} enabledIds={enabledIds} busy={busy} canManage={canManage} onConnect={connect} onToggle={toggle} onRecheck={recheck} onRevoke={revoke} onDelete={remove} onReview={openReview} />
        <div className="space-y-4">
          {registering && <RegisterServerForm busy={busy} canShare={canShare} onSubmit={register} onCancel={() => setRegistering(false)} />}
          {keyFor && (
            <form data-testid="api-key-form" onSubmit={(e) => { e.preventDefault(); void submitKey(); }}>
              <Card>
                <CardHeader>
                  <CardTitle><h2 className="text-base font-semibold">Connect to {keyFor.name} with an API key</h2></CardTitle>
                </CardHeader>
                <CardContent className="space-y-3">
                  <p className="text-xs text-muted-foreground">Stored encrypted; only ever sent to {keyFor.url}. It is never shown again.</p>
                  <div><label htmlFor="mcp-api-key" className="text-xs font-medium">API key</label><input id="mcp-api-key" type="password" autoComplete="off" className="w-full rounded-md border bg-card px-2 py-1.5 text-sm" value={apiKey} onChange={(e) => setApiKey(e.target.value)} /></div>
                  <div><label htmlFor="mcp-api-header" className="text-xs font-medium">Sent as</label>
                    <select id="mcp-api-header" className="w-full rounded-md border bg-card px-2 py-1.5 text-sm" value={keyHeader} onChange={(e) => setKeyHeader(e.target.value as "Authorization" | "X-API-Key")}>
                      <option value="Authorization">Authorization: Bearer …</option>
                      <option value="X-API-Key">X-API-Key header</option>
                    </select></div>
                  <div className="flex gap-2">
                    <button type="submit" disabled={busy || !apiKey} className="rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground disabled:opacity-60" data-testid="api-key-submit">Connect</button>
                    <button type="button" disabled={busy} onClick={() => setKeyFor(null)} className="rounded-md border px-3 py-1.5 text-sm">Cancel</button>
                  </div>
                </CardContent>
              </Card>
            </form>
          )}
          {review && <ConsentPanel serverName={review.registration.name} consent={review.consent} busy={busy} onAllow={allow} onCancel={() => setReview(null)} />}
          {!registering && !keyFor && !review && <p className="text-sm text-muted-foreground">Connect a server to review its tools, or register a new one.</p>}
        </div>
      </div>
    </AppNav>
  );
}
