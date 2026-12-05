"use client";

import { useState } from "react";
import { Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { createSsoProvider, updateSsoProvider } from "@/lib/api/sso";
import { adminErrorMessage, isGuid } from "@/lib/sso";
import type { SsoProvider, SsoProviderInput } from "@/types/sso";

interface Props {
  open: boolean;
  provider: SsoProvider | null; // null = create
  onClose: () => void;
  onSaved: () => void;
}

interface FormState {
  slug: string;
  display_name: string;
  tenant_id: string;
  client_id: string;
  client_secret: string;
  access_claim: string;
  require_mfa: boolean;
  acrs_value: string;
  allowed_email_domains: string;
  jit_provisioning: boolean;
  max_session_hours: string;
  enabled: boolean;
}

function initialState(p: SsoProvider | null): FormState {
  return {
    slug: p?.slug ?? "entra",
    display_name: p?.display_name ?? "Microsoft",
    tenant_id: p?.tenant_id ?? "",
    client_id: p?.client_id ?? "",
    client_secret: "",
    access_claim: p?.access_claim ?? "roles",
    require_mfa: p?.require_mfa ?? false,
    acrs_value: p?.acrs_value ?? "",
    allowed_email_domains: (p?.allowed_email_domains ?? []).join(", "),
    jit_provisioning: p?.jit_provisioning ?? false,
    max_session_hours: p?.max_session_hours?.toString() ?? "",
    enabled: p?.enabled ?? true,
  };
}

function buildInput(f: FormState, editing: boolean): SsoProviderInput {
  const domains = f.allowed_email_domains
    .split(",")
    .map((d) => d.trim().toLowerCase())
    .filter(Boolean);
  const hours = f.max_session_hours.trim();
  const input: SsoProviderInput = {
    display_name: f.display_name.trim(),
    tenant_id: f.tenant_id.trim(),
    client_id: f.client_id.trim(),
    access_claim: f.access_claim || null,
    require_mfa: f.require_mfa,
    acrs_value: f.acrs_value.trim() || null,
    allowed_email_domains: domains,
    jit_provisioning: f.jit_provisioning,
    max_session_hours: hours ? Number(hours) : null,
    enabled: f.enabled,
  };
  if (!editing) input.slug = f.slug.trim();
  if (f.client_secret) input.client_secret = f.client_secret; // write-only
  return input;
}

export function ProviderFormDialog({ open, provider, onClose, onSaved }: Props) {
  const editing = provider !== null;
  const [form, setForm] = useState<FormState>(() => initialState(provider));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const set = <K extends keyof FormState>(key: K, value: FormState[K]) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  const tenantInvalid = form.tenant_id.trim() !== "" && !isGuid(form.tenant_id);
  const canSave =
    !saving &&
    !tenantInvalid &&
    form.display_name.trim() !== "" &&
    form.tenant_id.trim() !== "" &&
    form.client_id.trim() !== "" &&
    (editing || (form.slug.trim() !== "" && form.client_secret !== ""));

  const handleSave = async () => {
    setSaving(true);
    setError(null);
    const input = buildInput(form, editing);
    const res = editing
      ? await updateSsoProvider(provider.id, input)
      : await createSsoProvider(input);
    setSaving(false);
    if (res.error) {
      setError(adminErrorMessage(res.error));
      return;
    }
    onSaved();
  };

  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-xl max-h-[90vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{editing ? "Edit provider" : "Add Microsoft Entra provider"}</DialogTitle>
          <DialogDescription>
            Register Catalyst as an app in your Entra tenant, then enter its details here.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-4 py-2">
          {error && (
            <Alert variant="destructive">
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}
          {provider && (
            <div className="space-y-1">
              <Label>Redirect URI</Label>
              <Input readOnly value={provider.redirect_uri} onFocus={(e) => e.currentTarget.select()} />
              <p className="text-xs text-muted-foreground">
                Add this as a Web redirect URI in the Entra app registration.
              </p>
            </div>
          )}
          <div className="grid grid-cols-2 gap-4">
            <div className="space-y-1">
              <Label htmlFor="sso-slug">Slug</Label>
              <Input
                id="sso-slug"
                value={form.slug}
                disabled={editing}
                onChange={(e) => set("slug", e.target.value)}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="sso-name">Button label</Label>
              <Input
                id="sso-name"
                value={form.display_name}
                onChange={(e) => set("display_name", e.target.value)}
              />
            </div>
          </div>
          <div className="space-y-1">
            <Label htmlFor="sso-tenant">Tenant ID</Label>
            <Input
              id="sso-tenant"
              value={form.tenant_id}
              placeholder="00000000-0000-0000-0000-000000000000"
              onChange={(e) => set("tenant_id", e.target.value)}
            />
            <p className={`text-xs ${tenantInvalid ? "text-destructive" : "text-muted-foreground"}`}>
              Must be the tenant GUID (Directory ID). &quot;common&quot;, &quot;organizations&quot; and
              &quot;consumers&quot; are not allowed.
            </p>
          </div>
          <div className="space-y-1">
            <Label htmlFor="sso-client-id">Client ID</Label>
            <Input
              id="sso-client-id"
              value={form.client_id}
              onChange={(e) => set("client_id", e.target.value)}
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor="sso-secret">Client secret</Label>
            <Input
              id="sso-secret"
              type="password"
              autoComplete="new-password"
              value={form.client_secret}
              placeholder={provider?.client_secret_set ? "set (leave blank to keep)" : "Paste client secret"}
              onChange={(e) => set("client_secret", e.target.value)}
            />
            <p className="text-xs text-muted-foreground">Write-only. It is never shown again after saving.</p>
          </div>
          <div className="grid grid-cols-2 gap-4">
            <div className="space-y-1">
              <Label htmlFor="sso-claim">Access claim</Label>
              <Input
                id="sso-claim"
                value={form.access_claim}
                placeholder="roles or groups"
                onChange={(e) => set("access_claim", e.target.value)}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="sso-hours">Max session (hours)</Label>
              <Input
                id="sso-hours"
                type="number"
                min={1}
                value={form.max_session_hours}
                placeholder="No limit"
                onChange={(e) => set("max_session_hours", e.target.value)}
              />
            </div>
          </div>
          <div className="space-y-1">
            <Label htmlFor="sso-domains">Allowed email domains</Label>
            <Input
              id="sso-domains"
              value={form.allowed_email_domains}
              placeholder="example.com, example.org"
              onChange={(e) => set("allowed_email_domains", e.target.value)}
            />
          </div>
          <div className="grid grid-cols-2 gap-4">
            <div className="flex items-center justify-between rounded-md border p-3">
              <Label htmlFor="sso-mfa">Require MFA</Label>
              <Switch id="sso-mfa" checked={form.require_mfa} onCheckedChange={(v) => set("require_mfa", v)} />
            </div>
            <div className="flex items-center justify-between rounded-md border p-3">
              <Label htmlFor="sso-jit">Create users on first sign-in</Label>
              <Switch
                id="sso-jit"
                checked={form.jit_provisioning}
                onCheckedChange={(v) => set("jit_provisioning", v)}
              />
            </div>
          </div>
          {form.require_mfa && (
            <div className="space-y-1">
              <Label htmlFor="sso-acrs">ACRS value</Label>
              <Input id="sso-acrs" value={form.acrs_value} onChange={(e) => set("acrs_value", e.target.value)} />
            </div>
          )}
          <div className="flex items-center justify-between rounded-md border p-3">
            <Label htmlFor="sso-enabled">Enabled</Label>
            <Switch id="sso-enabled" checked={form.enabled} onCheckedChange={(v) => set("enabled", v)} />
          </div>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={handleSave} disabled={!canSave}>
            {saving && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            {editing ? "Save changes" : "Add provider"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
