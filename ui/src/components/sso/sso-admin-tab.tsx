"use client";

import { useCallback, useEffect, useState } from "react";
import { Loader2, Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { listSsoProviders } from "@/lib/api/sso";
import { adminErrorMessage } from "@/lib/sso";
import type { SsoProvider } from "@/types/sso";
import { ProviderCard } from "./provider-card";
import { ProviderFormDialog } from "./provider-form-dialog";

/** Super-admin management of Entra SSO providers and access mappings. */
export function SsoAdminTab() {
  const [providers, setProviders] = useState<SsoProvider[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [dialog, setDialog] = useState<{ open: boolean; provider: SsoProvider | null }>({
    open: false,
    provider: null,
  });

  const load = useCallback(async () => {
    const res = await listSsoProviders();
    if (res.error) setError(adminErrorMessage(res.error));
    else {
      setError(null);
      setProviders(res.data?.providers ?? []);
    }
    setLoading(false);
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const openDialog = (provider: SsoProvider | null) => setDialog({ open: true, provider });
  const closeDialog = () => setDialog({ open: false, provider: null });

  if (loading) {
    return (
      <div className="flex justify-center py-12">
        <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div>
          <h3 className="text-lg font-medium">Single sign-on</h3>
          <p className="text-sm text-muted-foreground">
            Let people sign in with Microsoft Entra ID. The break-glass admin account always keeps
            password sign-in.
          </p>
        </div>
        <Button size="sm" onClick={() => openDialog(null)}>
          <Plus className="mr-2 h-4 w-4" />
          Add provider
        </Button>
      </div>
      {error && (
        <Alert variant="destructive">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}
      {providers.length === 0 && !error && (
        <p className="rounded-md border p-6 text-center text-sm text-muted-foreground">
          No providers configured.
        </p>
      )}
      {providers.map((p) => (
        <ProviderCard key={p.id} provider={p} onEdit={openDialog} onChanged={load} />
      ))}
      {dialog.open && (
        <ProviderFormDialog
          key={dialog.provider?.id ?? "new"}
          open
          provider={dialog.provider}
          onClose={closeDialog}
          onSaved={() => {
            closeDialog();
            load();
          }}
        />
      )}
    </div>
  );
}
