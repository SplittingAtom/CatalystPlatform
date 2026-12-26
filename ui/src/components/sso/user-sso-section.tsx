"use client";

import { useCallback, useEffect, useState } from "react";
import { Loader2, Unlink } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  addExpectedSsoLink,
  getUserSsoIdentities,
  listSsoProviders,
  removeExpectedSsoLink,
  unlinkUserSsoIdentity,
} from "@/lib/api/sso";
import { adminErrorMessage } from "@/lib/sso";
import type { SsoProvider, SsoUserIdentities } from "@/types/sso";

interface Props {
  userId: string;
}

/** SSO identities, expected-link and unlink controls for one user (admin). */
export function UserSsoSection({ userId }: Props) {
  const [info, setInfo] = useState<SsoUserIdentities | null>(null);
  const [providers, setProviders] = useState<SsoProvider[]>([]);
  const [pick, setPick] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    const [i, p] = await Promise.all([getUserSsoIdentities(userId), listSsoProviders()]);
    if (i.data) setInfo(i.data);
    if (i.error) setError(adminErrorMessage(i.error));
    if (p.data) setProviders(p.data.providers);
    setLoading(false);
  }, [userId]);

  useEffect(() => {
    load();
  }, [load]);

  const run = async (action: () => Promise<{ error?: string }>) => {
    setError(null);
    const res = await action();
    if (res.error) setError(adminErrorMessage(res.error));
    else load();
  };

  if (loading) return <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />;
  if (!info && !error) return null;

  const providerName = (id: string) => providers.find((p) => p.id === id)?.display_name ?? "provider";
  const linkedIds = new Set(info?.identities.map((i) => i.provider_id));
  const expectedIds = new Set(info?.expected_links.map((e) => e.provider_id));
  const available = providers.filter((p) => !linkedIds.has(p.id) && !expectedIds.has(p.id));

  return (
    <div className="space-y-3 rounded-md border p-3">
      <div className="flex flex-wrap items-center gap-2">
        <h4 className="text-sm font-medium">Single sign-on</h4>
        {info?.is_idp_managed && <Badge variant="secondary">SSO only</Badge>}
        {info?.setup_super_admin && <Badge variant="outline">Break-glass account</Badge>}
      </div>
      {error && (
        <Alert variant="destructive">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}
      {info?.identities.length === 0 && info.expected_links.length === 0 && (
        <p className="text-sm text-muted-foreground">No Microsoft account linked.</p>
      )}
      {info?.identities.map((i) => (
        <div key={i.provider_id} className="flex items-center justify-between text-sm">
          <span>
            {i.provider_name}{" "}
            <span className="text-muted-foreground">
              linked {new Date(i.linked_at).toLocaleDateString()}
              {i.last_sign_in_at && `, last sign-in ${new Date(i.last_sign_in_at).toLocaleDateString()}`}
            </span>
          </span>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => {
              if (confirm(`Unlink ${i.provider_name} from this user? Their active sessions from it will end.`))
                run(() => unlinkUserSsoIdentity(userId, i.provider_id));
            }}
          >
            <Unlink className="mr-1 h-4 w-4" />
            Unlink
          </Button>
        </div>
      ))}
      {info?.expected_links.map((e) => (
        <div key={e.provider_id} className="flex items-center justify-between text-sm">
          <span>
            Expecting {providerName(e.provider_id)} link{" "}
            <span className="text-muted-foreground">until {new Date(e.expires_at).toLocaleString()}</span>
          </span>
          <Button variant="ghost" size="sm" onClick={() => run(() => removeExpectedSsoLink(userId, e.provider_id))}>
            Cancel
          </Button>
        </div>
      ))}
      {available.length > 0 && !info?.setup_super_admin && (
        <div className="flex gap-2">
          <Select value={pick} onValueChange={setPick}>
            <SelectTrigger className="w-56">
              <SelectValue placeholder="Provider" />
            </SelectTrigger>
            <SelectContent>
              {available.map((p) => (
                <SelectItem key={p.id} value={p.id}>
                  {p.display_name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Button
            variant="outline"
            size="sm"
            disabled={!pick}
            onClick={() => {
              const id = pick;
              setPick("");
              run(() => addExpectedSsoLink(userId, id));
            }}
          >
            Expect SSO link
          </Button>
        </div>
      )}
    </div>
  );
}
