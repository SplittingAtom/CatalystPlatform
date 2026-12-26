"use client";

import { useCallback, useEffect, useState } from "react";
import { Loader2, Plus, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { listGroups } from "@/lib/api";
import { createSsoMapping, deleteSsoMapping, listSsoMappings } from "@/lib/api/sso";
import { adminErrorMessage } from "@/lib/sso";
import type { GroupSummary } from "@/types/auth";
import type { SsoMapping } from "@/types/sso";

interface Props {
  providerId: string;
  claimName: string | null;
}

export function MappingsSection({ providerId, claimName }: Props) {
  const [mappings, setMappings] = useState<SsoMapping[]>([]);
  const [groups, setGroups] = useState<GroupSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [claimValue, setClaimValue] = useState("");
  const [groupId, setGroupId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    const [m, g] = await Promise.all([listSsoMappings(providerId), listGroups()]);
    if (m.data) setMappings(m.data.mappings);
    if (m.error) setError(adminErrorMessage(m.error));
    if (g.data) setGroups(g.data.groups);
    setLoading(false);
  }, [providerId]);

  useEffect(() => {
    load();
  }, [load]);

  const groupName = (m: SsoMapping) =>
    m.group_name ?? groups.find((g) => g.id === m.group_id)?.name ?? m.group_id;

  const handleAdd = async () => {
    setBusy(true);
    setError(null);
    const res = await createSsoMapping(providerId, claimValue.trim(), groupId);
    setBusy(false);
    if (res.error) {
      setError(adminErrorMessage(res.error));
      return;
    }
    setClaimValue("");
    setGroupId("");
    load();
  };

  const handleDelete = async (id: string) => {
    setError(null);
    const res = await deleteSsoMapping(providerId, id);
    if (res.error) setError(adminErrorMessage(res.error));
    else load();
  };

  if (loading) return <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />;

  return (
    <div className="space-y-3">
      <div>
        <h4 className="text-sm font-medium">Access mappings</h4>
        <p className="text-xs text-muted-foreground">
          Map a value of the Entra {claimName ?? "access"} claim to a Catalyst group.
        </p>
      </div>
      {error && (
        <Alert variant="destructive">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}
      <ul className="divide-y rounded-md border">
        {mappings.length === 0 && (
          <li className="p-3 text-sm text-muted-foreground">No mappings yet.</li>
        )}
        {mappings.map((m) => (
          <li key={m.id} className="flex items-center justify-between p-2 text-sm">
            <span>
              <code className="rounded bg-muted px-1">{m.claim_value}</code> &rarr; {groupName(m)}
            </span>
            <Button variant="ghost" size="icon" aria-label="Delete mapping" onClick={() => handleDelete(m.id)}>
              <Trash2 className="h-4 w-4" />
            </Button>
          </li>
        ))}
      </ul>
      <div className="flex gap-2">
        <Input
          value={claimValue}
          placeholder="Claim value, e.g. Catalyst.Viewer"
          onChange={(e) => setClaimValue(e.target.value)}
        />
        <Select value={groupId} onValueChange={setGroupId}>
          <SelectTrigger className="w-64">
            <SelectValue placeholder="Select group" />
          </SelectTrigger>
          <SelectContent>
            {groups.map((g) => (
              <SelectItem key={g.id} value={g.id}>
                {g.name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Button onClick={handleAdd} disabled={busy || !claimValue.trim() || !groupId}>
          <Plus className="mr-1 h-4 w-4" />
          Add
        </Button>
      </div>
    </div>
  );
}
