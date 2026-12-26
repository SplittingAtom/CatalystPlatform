"use client";

import { useCallback, useEffect, useState } from "react";
import { Loader2, Unlink } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { listMySsoIdentities, unlinkMySsoIdentity } from "@/lib/api/sso";
import { adminErrorMessage } from "@/lib/sso";
import type { SsoIdentity } from "@/types/sso";

/** Personal "Sign-in methods" card. Hidden when the user has no SSO identities. */
export function MySignInMethodsCard() {
  const [identities, setIdentities] = useState<SsoIdentity[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    const res = await listMySsoIdentities();
    setIdentities(res.data?.identities ?? []);
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const unlink = async (i: SsoIdentity) => {
    if (!confirm(`Unlink ${i.provider_name}? You will no longer be able to sign in with it.`)) return;
    setError(null);
    const res = await unlinkMySsoIdentity(i.provider_id);
    if (res.error) setError(adminErrorMessage(res.error));
    else load();
  };

  if (identities === null) return <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />;
  if (identities.length === 0) return null;

  return (
    <Card>
      <CardHeader>
        <CardTitle>Sign-in methods</CardTitle>
        <CardDescription>Accounts you can use to sign in to Catalyst.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {error && (
          <Alert variant="destructive">
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}
        {identities.map((i) => (
          <div key={i.provider_id} className="flex items-center justify-between text-sm">
            <span>
              {i.provider_name}{" "}
              <span className="text-muted-foreground">
                linked {new Date(i.linked_at).toLocaleDateString()}
              </span>
            </span>
            <Button variant="ghost" size="sm" onClick={() => unlink(i)}>
              <Unlink className="mr-1 h-4 w-4" />
              Unlink
            </Button>
          </div>
        ))}
      </CardContent>
    </Card>
  );
}
