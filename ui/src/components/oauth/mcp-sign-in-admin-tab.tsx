"use client";

import { useCallback, useEffect, useState } from "react";
import { Ban, Loader2, Undo2, Unplug } from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { useAuth } from "@/components/auth/auth-provider";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import {
  getOAuthSettings,
  listAllConnections,
  listOAuthClients,
  revokeConnection,
  saveOAuthSettings,
  setOAuthClientBlocked,
} from "@/lib/api/oauth";
import {
  accessLabel,
  connectionLabel,
  connectionsByClient,
  connectionsError,
  lastUsedLabel,
  lifetimeProblem,
  switchOffWarning,
} from "@/lib/oauth-connections";
import type { OAuthAdminClient, OAuthConnection, OAuthSignInSettings } from "@/types/oauth";
import { ConnectionIdentity } from "./connection-identity";

type Confirm =
  | { kind: "off"; what: "mcp" | "web" }
  | { kind: "block"; client: OAuthAdminClient; connections: number }
  | { kind: "revoke"; connection: OAuthConnection };

const fetchAll = () => Promise.all([getOAuthSettings(), listOAuthClients(), listAllConnections()]);

/** Super-admin: the switches, the applications and everyone's connections. */
export function McpSignInAdminTab() {
  const [settings, setSettings] = useState<OAuthSignInSettings | null>(null);
  const [clients, setClients] = useState<OAuthAdminClient[]>([]);
  const [connections, setConnections] = useState<OAuthConnection[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<Confirm | null>(null);
  const [busy, setBusy] = useState(false);
  const [refreshDays, setRefreshDays] = useState("");
  const [maxDays, setMaxDays] = useState("");

  const show = useCallback((loaded: Awaited<ReturnType<typeof fetchAll>>) => {
    const [s, c, g] = loaded;
    const failed = s.error ?? c.error ?? g.error;
    setError(failed ? connectionsError(failed) : null);
    if (s.data) {
      setSettings(s.data);
      setRefreshDays(String(s.data.refresh_days));
      setMaxDays(String(s.data.max_days));
    }
    if (c.data) setClients(c.data.clients ?? []);
    if (g.data) setConnections(g.data.connections ?? []);
    setLoading(false);
  }, []);
  const load = useCallback(async () => show(await fetchAll()), [show]);

  // The session is restored after the first render: ask only once there is one.
  const { user, isLoading } = useAuth();
  const signedIn = !isLoading && user !== null;
  useEffect(() => {
    if (!signedIn) return;
    let cancelled = false;
    fetchAll().then((loaded) => {
      if (!cancelled) show(loaded);
    });
    return () => {
      cancelled = true;
    };
  }, [show, signedIn]);

  const run = async (action: () => Promise<{ error?: string }>) => {
    setBusy(true);
    setError(null);
    const res = await action();
    setBusy(false);
    setConfirm(null);
    if (res.error) setError(connectionsError(res.error));
    await load();
  };

  if (loading) {
    return (
      <div className="flex justify-center py-12">
        <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
      </div>
    );
  }

  const perClient = connectionsByClient(connections);
  const problem = lifetimeProblem(Number(refreshDays), Number(maxDays), settings?.limits.max_days ?? 365);
  const lifetimesChanged =
    settings !== null && (Number(refreshDays) !== settings.refresh_days || Number(maxDays) !== settings.max_days);

  return (
    <div className="space-y-8" data-testid="mcp-sign-in-admin">
      {error && (
        <Alert variant="destructive" data-testid="mcp-admin-error">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      {settings && (
        <section className="space-y-4">
          <div>
            <h3 className="text-lg font-medium">Sign-in through Catalyst</h3>
            <p className="text-sm text-muted-foreground">
              Lets people use their Catalyst account to connect an application to the MCP servers, and to sign
              in to web applications such as Hadron. Each has its own switch. API keys work either way.
            </p>
          </div>
          <div className="flex items-start justify-between gap-4 rounded-md border p-4">
            <div>
              <Label htmlFor="mcp-enabled">Allow sign-in for MCP</Label>
              <p className="text-sm text-muted-foreground">
                Off: applications connected to the MCP servers by sign-in stop working within half a minute and
                nobody can connect a new one. Web applications are not affected. Connections are kept and work
                again when this is turned back on.
              </p>
            </div>
            <Switch
              id="mcp-enabled"
              data-testid="mcp-enabled"
              checked={settings.enabled}
              disabled={busy}
              onCheckedChange={(on) =>
                on ? run(() => saveOAuthSettings({ enabled: true })) : setConfirm({ kind: "off", what: "mcp" })
              }
            />
          </div>
          <div className="flex items-start justify-between gap-4 rounded-md border p-4">
            <div>
              <Label htmlFor="web-enabled">Allow sign-in for web applications</Label>
              <p className="text-sm text-muted-foreground">
                Off: nobody can sign in to a web application through Catalyst, and people already signed in to one
                are refused within about a minute. The MCP servers are not affected.
              </p>
            </div>
            <Switch
              id="web-enabled"
              data-testid="web-enabled"
              checked={settings.web_enabled}
              disabled={busy}
              onCheckedChange={(on) =>
                on ? run(() => saveOAuthSettings({ web_enabled: true })) : setConfirm({ kind: "off", what: "web" })
              }
            />
          </div>
          <div className="flex items-start justify-between gap-4 rounded-md border p-4">
            <div>
              <Label htmlFor="mcp-dynamic">Let applications register themselves</Label>
              <p className="text-sm text-muted-foreground">
                Needed only by applications that cannot publish their own details at an address. Such an
                application is shown to people as not verified. Leave off unless one needs it.
              </p>
            </div>
            <Switch
              id="mcp-dynamic"
              data-testid="mcp-dynamic-registration"
              checked={settings.dynamic_registration}
              disabled={busy || !settings.enabled}
              onCheckedChange={(on) => run(() => saveOAuthSettings({ dynamic_registration: on }))}
            />
          </div>
          <form
            className="space-y-3 rounded-md border p-4"
            onSubmit={(event) => {
              event.preventDefault();
              if (!problem)
                run(() => saveOAuthSettings({ refresh_days: Number(refreshDays), max_days: Number(maxDays) }));
            }}
          >
            <div className="grid gap-4 sm:grid-cols-2">
              <div className="space-y-1">
                <Label htmlFor="mcp-refresh-days">Days a connection lasts when unused</Label>
                <Input
                  id="mcp-refresh-days"
                  data-testid="mcp-refresh-days"
                  type="number"
                  min={1}
                  max={settings.limits.max_days}
                  value={refreshDays}
                  onChange={(e) => setRefreshDays(e.target.value)}
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="mcp-max-days">Days before it must be approved again</Label>
                <Input
                  id="mcp-max-days"
                  data-testid="mcp-max-days"
                  type="number"
                  min={1}
                  max={settings.limits.max_days}
                  value={maxDays}
                  onChange={(e) => setMaxDays(e.target.value)}
                />
              </div>
            </div>
            {problem && lifetimesChanged && (
              <p className="text-sm text-destructive" data-testid="mcp-lifetime-problem">
                {problem}
              </p>
            )}
            <Button type="submit" size="sm" disabled={busy || !lifetimesChanged || problem !== null} data-testid="mcp-save-lifetimes">
              Save
            </Button>
          </form>
        </section>
      )}

      <section className="space-y-3">
        <div>
          <h3 className="text-lg font-medium">Applications</h3>
          <p className="text-sm text-muted-foreground">
            Every application that has asked to connect. Blocking one ends its connections for everyone and
            refuses new ones.
          </p>
        </div>
        {clients.length === 0 ? (
          <p className="text-sm text-muted-foreground">No application has asked to connect yet.</p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Application</TableHead>
                <TableHead>Connections</TableHead>
                <TableHead>Last used</TableHead>
                <TableHead className="w-0" />
              </TableRow>
            </TableHeader>
            <TableBody>
              {clients.map((c) => {
                const count = perClient.get(c.id)?.length ?? 0;
                return (
                  <TableRow key={c.id} data-testid="mcp-client-row" data-client={c.id} data-blocked={c.blocked}>
                    <TableCell className="max-w-[22rem]">
                      <ConnectionIdentity client={c} />
                      {c.blocked && (
                        <Badge variant="destructive" className="mt-1">
                          Blocked
                        </Badge>
                      )}
                    </TableCell>
                    <TableCell>{count}</TableCell>
                    <TableCell>{lastUsedLabel(c.last_used_at)}</TableCell>
                    <TableCell>
                      {c.blocked ? (
                        <Button
                          variant="outline"
                          size="sm"
                          disabled={busy}
                          onClick={() => run(() => setOAuthClientBlocked(c.id, false))}
                          data-testid="mcp-client-unblock"
                        >
                          <Undo2 className="mr-1 h-4 w-4" />
                          Unblock
                        </Button>
                      ) : (
                        <Button
                          variant="outline"
                          size="sm"
                          disabled={busy}
                          onClick={() => setConfirm({ kind: "block", client: c, connections: count })}
                          data-testid="mcp-client-block"
                        >
                          <Ban className="mr-1 h-4 w-4" />
                          Block
                        </Button>
                      )}
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        )}
      </section>

      <section className="space-y-3">
        <div>
          <h3 className="text-lg font-medium">Connections</h3>
          <p className="text-sm text-muted-foreground">Who has connected which application to which server.</p>
        </div>
        {connections.length === 0 ? (
          <p className="text-sm text-muted-foreground" data-testid="mcp-connections-empty">
            Nobody has a connected application.
          </p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Person</TableHead>
                <TableHead>Application</TableHead>
                <TableHead>Server</TableHead>
                <TableHead>Access</TableHead>
                <TableHead>Last used</TableHead>
                <TableHead className="w-0" />
              </TableRow>
            </TableHeader>
            <TableBody>
              {connections.map((c) => (
                <TableRow key={c.id} data-testid="mcp-connection-row" data-connection={c.id}>
                  <TableCell data-testid="mcp-connection-person">{c.user?.email ?? c.user?.id ?? "Unknown"}</TableCell>
                  <TableCell className="max-w-[18rem]">
                    <ConnectionIdentity client={c.client} />
                  </TableCell>
                  <TableCell title={c.resource.address}>{c.resource.name}</TableCell>
                  <TableCell>{accessLabel(c.scope)}</TableCell>
                  <TableCell>{lastUsedLabel(c.last_used_at)}</TableCell>
                  <TableCell>
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={busy}
                      onClick={() => setConfirm({ kind: "revoke", connection: c })}
                      data-testid="mcp-connection-revoke"
                    >
                      <Unplug className="mr-1 h-4 w-4" />
                      Disconnect
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </section>

      <AlertDialog open={confirm !== null} onOpenChange={(open) => !open && !busy && setConfirm(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {confirm?.kind === "off" &&
                (confirm.what === "web" ? "Turn off sign-in for web applications?" : "Turn off sign-in for MCP?")}
              {confirm?.kind === "block" && "Block this application?"}
              {confirm?.kind === "revoke" && "Disconnect this application?"}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {confirm?.kind === "off" && switchOffWarning(confirm.what, connections)}
              {confirm?.kind === "block" &&
                `${connectionLabel(confirm.client).heading}: ${confirm.connections} connection${confirm.connections === 1 ? "" : "s"} will end now, for everyone, and it cannot connect again until you unblock it. Unblocking does not bring the connections back.`}
              {confirm?.kind === "revoke" &&
                `${confirm.connection.user?.email ?? "This person"} loses this connection to ${confirm.connection.resource.name}. They can connect it again by signing in.`}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={busy}>Cancel</AlertDialogCancel>
            <AlertDialogAction
              disabled={busy}
              data-testid="mcp-confirm"
              onClick={(event) => {
                event.preventDefault();
                if (!confirm) return;
                if (confirm.kind === "off")
                  run(() => saveOAuthSettings(confirm.what === "web" ? { web_enabled: false } : { enabled: false }));
                else if (confirm.kind === "block") run(() => setOAuthClientBlocked(confirm.client.id, true));
                else run(() => revokeConnection(confirm.connection.id));
              }}
            >
              {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              {confirm?.kind === "off" ? "Turn off" : confirm?.kind === "block" ? "Block" : "Disconnect"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
