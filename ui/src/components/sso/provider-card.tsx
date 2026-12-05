"use client";

import { useState } from "react";
import { CheckCircle2, Loader2, Pencil, Trash2, XCircle } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { deleteSsoProvider, testSsoProvider, updateSsoProvider } from "@/lib/api/sso";
import { adminErrorMessage } from "@/lib/sso";
import type { SsoProvider, SsoTestResult } from "@/types/sso";
import { MappingsSection } from "./mappings-section";

interface Props {
  provider: SsoProvider;
  onEdit: (p: SsoProvider) => void;
  onChanged: () => void;
}

export function ProviderCard({ provider, onEdit, onChanged }: Props) {
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<SsoTestResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const secretManaged = provider.managed_by === "secret";

  const handleTest = async () => {
    setTesting(true);
    setTestResult(null);
    const res = await testSsoProvider(provider.id);
    setTesting(false);
    if (res.error) setError(adminErrorMessage(res.error));
    else setTestResult(res.data ?? null);
  };

  const handleToggle = async (enabled: boolean) => {
    setError(null);
    const res = await updateSsoProvider(provider.id, { enabled });
    if (res.error) setError(adminErrorMessage(res.error));
    onChanged();
  };

  const handleDelete = async () => {
    if (!confirm(`Delete provider "${provider.display_name}"? Active sessions from it will be signed out.`)) return;
    setError(null);
    const res = await deleteSsoProvider(provider.id);
    if (res.error) setError(adminErrorMessage(res.error));
    else onChanged();
  };

  return (
    <div className="space-y-4 rounded-lg border p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <h3 className="font-medium">{provider.display_name}</h3>
          <Badge variant="outline">{provider.slug}</Badge>
          {secretManaged && <Badge variant="secondary">Managed by Secret</Badge>}
          <Badge variant="outline">{provider.linked_identities} linked</Badge>
        </div>
        <div className="flex items-center gap-2">
          <label className="flex items-center gap-2 text-sm">
            Enabled
            <Switch checked={provider.enabled} onCheckedChange={handleToggle} />
          </label>
          <Button variant="outline" size="sm" onClick={handleTest} disabled={testing}>
            {testing && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            Test connection
          </Button>
          <Button variant="outline" size="sm" onClick={() => onEdit(provider)} disabled={secretManaged}>
            <Pencil className="mr-1 h-4 w-4" />
            Edit
          </Button>
          <Button variant="outline" size="sm" onClick={handleDelete} disabled={secretManaged}>
            <Trash2 className="mr-1 h-4 w-4" />
            Delete
          </Button>
        </div>
      </div>
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
        <dt className="text-muted-foreground">Tenant</dt>
        <dd className="font-mono">{provider.tenant_id}</dd>
        <dt className="text-muted-foreground">Client ID</dt>
        <dd className="font-mono">{provider.client_id}</dd>
        <dt className="text-muted-foreground">Client secret</dt>
        <dd>{provider.client_secret_set ? "set" : "not set"}</dd>
        <dt className="text-muted-foreground">Redirect URI</dt>
        <dd className="break-all font-mono">{provider.redirect_uri}</dd>
      </dl>
      {testResult && (
        <Alert variant={testResult.ok ? "default" : "destructive"}>
          {testResult.ok ? <CheckCircle2 className="h-4 w-4" /> : <XCircle className="h-4 w-4" />}
          <AlertDescription>
            {testResult.ok ? "Connection OK." : testResult.message ?? "Connection test failed."}
          </AlertDescription>
        </Alert>
      )}
      {error && (
        <Alert variant="destructive">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}
      <MappingsSection providerId={provider.id} claimName={provider.access_claim} />
    </div>
  );
}
