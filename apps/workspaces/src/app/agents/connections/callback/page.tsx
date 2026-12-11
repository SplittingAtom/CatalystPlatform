"use client";

import { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { Plug } from "lucide-react";
import { Card, CardContent, PageHeader } from "@catalyst/ui";
import { AppNav } from "@/components/app-nav";
import { ConsentPanel } from "@/components/agents/consent-panel";
import { PENDING_OAUTH_KEY, completeMcpOAuth, consentMcp, readPendingOAuth, type McpConnectReply, type PendingOAuth } from "@/lib/agents";
import { SessionError, catalystLoginUrl } from "@/lib/session";

/** The OAuth redirect lands here (browser), then the BFF (bearer) finishes the exchange on compute (D7). */
export default function McpOAuthCallbackPage() {
  return (
    <Suspense fallback={null}>
      <Callback />
    </Suspense>
  );
}

function Callback() {
  const params = useSearchParams();
  const [pending, setPending] = useState<PendingOAuth | null>(null);
  const [reply, setReply] = useState<McpConnectReply | null>(null);
  const [status, setStatus] = useState<"working" | "consent" | "done" | "error" | "unauthed">("working");
  const [message, setMessage] = useState("Finishing sign-in…");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const code = params.get("code"), state = params.get("state"), iss = params.get("iss"), err = params.get("error");
    let stored: PendingOAuth | null = null;
    try { stored = readPendingOAuth(sessionStorage.getItem(PENDING_OAUTH_KEY)); } catch { stored = null; }
    try { window.history.replaceState(null, "", window.location.pathname); } catch { /* history unavailable */ }
    setPending(stored);
    if (err) { setStatus("error"); setMessage(`The server refused: ${err}${params.get("error_description") ? ` — ${params.get("error_description")}` : ""}`); return; }
    if (!code || !state) { setStatus("error"); setMessage("Missing code or state in the callback URL."); return; }
    if (!stored || stored.state !== state) { setStatus("error"); setMessage("This sign-in was not started from this browser session. Start again from MCP connections."); return; }
    completeMcpOAuth(stored.registration_id, stored.workspace_ref, state, code, iss)
      .then((r) => { try { sessionStorage.removeItem(PENDING_OAUTH_KEY); } catch { /* ignore */ } setReply(r); setStatus("consent"); })
      .catch((e: unknown) => { if (e instanceof SessionError) setStatus("unauthed"); else { setStatus("error"); setMessage(e instanceof Error ? e.message : String(e)); } });
  }, [params]);

  const allow = (toolsHash: string, exposed: string[]) => {
    if (!pending || !reply) return;
    setBusy(true);
    consentMcp(reply.connection.id, pending.workspace_ref, toolsHash, exposed)
      .then(() => { setStatus("done"); setMessage(`${exposed.length} tool${exposed.length === 1 ? "" : "s"} from ${pending.name} allowed.`); })
      .catch((e: unknown) => { setStatus("error"); setMessage(e instanceof Error ? e.message : String(e)); })
      .finally(() => setBusy(false));
  };

  if (status === "unauthed") {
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
      <PageHeader title={<span className="inline-flex items-center gap-2"><Plug className="h-6 w-6 text-primary" /> Connecting {pending?.name ?? "MCP server"}</span>} />
      {status === "consent" && reply && pending ? (
        <ConsentPanel serverName={pending.name} consent={reply.consent} busy={busy} onAllow={allow} onCancel={() => { setStatus("done"); setMessage("Connected. Review the tools later from MCP connections."); }} />
      ) : (
        <p className={`text-sm ${status === "error" ? "text-status-error" : "text-muted-foreground"}`} data-testid="oauth-status" data-status={status}>{message}</p>
      )}
      {(status === "done" || status === "error") && <a href="/agents/connections" className="mt-4 inline-block rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground">Back to MCP connections</a>}
    </AppNav>
  );
}
