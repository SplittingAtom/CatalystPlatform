"use client";

import { useCallback, useEffect, useState } from "react";
import { Loader2, Plug, Unplug } from "lucide-react";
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
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { disconnectMyConnection, listMyConnections } from "@/lib/api/oauth";
import { accessLabel, connectionLabel, connectionsError, lastUsedLabel } from "@/lib/oauth-connections";
import type { OAuthConnection } from "@/types/oauth";
import { ConnectionIdentity } from "./connection-identity";

/** Settings: the applications this person has connected to the MCP servers. */
export function ConnectedApplicationsCard() {
  const [connections, setConnections] = useState<OAuthConnection[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [asking, setAsking] = useState<OAuthConnection | null>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const { user, isLoading } = useAuth();

  // null: not loaded. A failed load leaves it null, so the card never says
  // "nothing connected" when it simply could not find out.
  const show = useCallback((res: Awaited<ReturnType<typeof listMyConnections>>) => {
    if (res.error) {
      setError(connectionsError(res.error));
      setFailed(true);
    } else {
      setFailed(false);
      setConnections(res.data?.connections ?? []);
    }
  }, []);
  const load = useCallback(async () => show(await listMyConnections()), [show]);

  // The session is restored after the first render: ask only once there is one.
  const signedIn = !isLoading && user !== null;
  useEffect(() => {
    if (!signedIn) return;
    let cancelled = false;
    listMyConnections().then((res) => {
      if (!cancelled) show(res);
    });
    return () => {
      cancelled = true;
    };
  }, [show, signedIn]);

  const disconnect = async () => {
    if (!asking) return;
    setBusy(true);
    setError(null);
    const res = await disconnectMyConnection(asking.id);
    setBusy(false);
    setAsking(null);
    if (res.error) setError(connectionsError(res.error));
    else setError(null);
    await load();
  };

  // No sign-in, no connections: with authentication off the card has nothing to show.
  if (!isLoading && !user) return null;

  return (
    <Card data-testid="connected-applications">
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Plug className="h-5 w-5" />
          Connected applications
        </CardTitle>
        <CardDescription>
          Applications you have let use Catalyst or Foundry as you. Disconnecting one stops its access within
          half a minute.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {error && (
          <Alert variant="destructive" data-testid="connections-error">
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}
        {connections === null ? (
          failed ? (
            <Button variant="outline" size="sm" onClick={load} data-testid="connections-retry">
              Try again
            </Button>
          ) : (
            <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
          )
        ) : connections.length === 0 ? (
          <p className="text-sm text-muted-foreground" data-testid="connections-empty">
            No applications are connected. One appears here after you approve it at sign-in.
          </p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Application</TableHead>
                <TableHead>Server</TableHead>
                <TableHead>Access</TableHead>
                <TableHead>Last used</TableHead>
                <TableHead className="w-0" />
              </TableRow>
            </TableHeader>
            <TableBody>
              {connections.map((c) => (
                <TableRow key={c.id} data-testid="connection-row" data-connection={c.id}>
                  <TableCell className="max-w-[18rem]">
                    <ConnectionIdentity client={c.client} />
                  </TableCell>
                  <TableCell data-testid="connection-server" title={c.resource.address}>
                    {c.resource.name}
                  </TableCell>
                  <TableCell data-testid="connection-access">{accessLabel(c.scope)}</TableCell>
                  <TableCell data-testid="connection-last-used">{lastUsedLabel(c.last_used_at)}</TableCell>
                  <TableCell>
                    <Button variant="outline" size="sm" onClick={() => setAsking(c)} data-testid="connection-disconnect">
                      <Unplug className="mr-1 h-4 w-4" />
                      Disconnect
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </CardContent>

      <AlertDialog open={asking !== null} onOpenChange={(open) => !open && !busy && setAsking(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Disconnect this application?</AlertDialogTitle>
            <AlertDialogDescription>
              {asking && (
                <>
                  {connectionLabel(asking.client).heading} loses its access to {asking.resource.name}. To use it
                  again you sign in and approve it again.
                </>
              )}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={busy}>Keep connected</AlertDialogCancel>
            <AlertDialogAction
              disabled={busy}
              onClick={(event) => {
                event.preventDefault();
                disconnect();
              }}
              data-testid="connection-disconnect-confirm"
            >
              {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              Disconnect
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </Card>
  );
}
