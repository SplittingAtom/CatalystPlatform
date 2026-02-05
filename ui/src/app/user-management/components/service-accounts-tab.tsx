"use client";

import { useState, useEffect, useCallback } from "react";
import { Check, Copy, Key, Loader2, MoreHorizontal, Plus, RefreshCw, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import {
  listServiceAccounts,
  createServiceAccount,
  rotateServiceAccountKey,
  deleteServiceAccount,
  listRoles,
} from "@/lib/api";
import type { ServiceAccount, Role, Permission } from "@/types/auth";
import { PermissionMatrix } from "./permission-matrix";

export function ServiceAccountsTab() {
  const [accounts, setAccounts] = useState<ServiceAccount[]>([]);
  const [roles, setRoles] = useState<Role[]>([]);
  const [loading, setLoading] = useState(true);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [formData, setFormData] = useState({
    name: "",
    description: "",
    role_id: "",
    permissions: [] as Permission[],
  });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [newApiKey, setNewApiKey] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [accountsRes, rolesRes] = await Promise.all([
        listServiceAccounts(),
        listRoles(),
      ]);
      if (accountsRes.data) setAccounts(accountsRes.data.accounts);
      if (rolesRes.data) setRoles(rolesRes.data.roles);
    } catch {
      setError("Failed to load service accounts");
    }
    setLoading(false);
  }, []);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const openCreateDialog = () => {
    setFormData({ name: "", description: "", role_id: "", permissions: [] });
    setDialogOpen(true);
    setError(null);
    setNewApiKey(null);
  };

  const handleCreate = async () => {
    setSaving(true);
    setError(null);
    try {
      const res = await createServiceAccount({
        name: formData.name,
        description: formData.description || undefined,
        role_id: formData.role_id || undefined,
        permissions: formData.permissions,
      });
      if (res.data?.api_key) {
        setNewApiKey(res.data.api_key);
      }
      loadData();
    } catch {
      setError("Failed to create service account");
    }
    setSaving(false);
  };

  const handleRotateKey = async (accountId: string) => {
    if (!confirm("Are you sure you want to rotate this API key? The old key will be invalidated.")) return;
    try {
      const res = await rotateServiceAccountKey(accountId);
      if (res.data?.api_key) {
        setNewApiKey(res.data.api_key);
        setDialogOpen(true);
      }
      loadData();
    } catch {
      setError("Failed to rotate API key");
    }
  };

  const handleDelete = async (accountId: string) => {
    if (!confirm("Are you sure you want to delete this service account?")) return;
    try {
      await deleteServiceAccount(accountId);
      loadData();
    } catch {
      setError("Failed to delete service account");
    }
  };

  const copyToClipboard = async () => {
    if (!newApiKey) return;

    try {
      // Try modern Clipboard API first (requires HTTPS)
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(newApiKey);
      } else {
        // Fallback for HTTP: use temporary textarea
        const textarea = document.createElement("textarea");
        textarea.value = newApiKey;
        textarea.style.position = "fixed";
        textarea.style.left = "-9999px";
        document.body.appendChild(textarea);
        textarea.select();
        document.execCommand("copy");
        document.body.removeChild(textarea);
      }
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch (err) {
      console.error("Failed to copy to clipboard:", err);
      setError("Failed to copy to clipboard. Please copy manually.");
    }
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center py-12">
        <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex justify-between items-center">
        <h3 className="text-lg font-medium">Service Accounts ({accounts.length})</h3>
        <Button onClick={openCreateDialog} size="sm">
          <Plus className="h-4 w-4 mr-2" />
          Create Service Account
        </Button>
      </div>

      {error && (
        <Alert variant="destructive">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      <div className="border rounded-lg">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Name</TableHead>
              <TableHead>Key Prefix</TableHead>
              <TableHead>Status</TableHead>
              <TableHead>Last Used</TableHead>
              <TableHead className="w-[50px]"></TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {accounts.map((account) => (
              <TableRow key={account.id}>
                <TableCell>
                  <div>
                    <div className="font-medium">{account.name}</div>
                    {account.description && (
                      <div className="text-sm text-muted-foreground">
                        {account.description}
                      </div>
                    )}
                  </div>
                </TableCell>
                <TableCell>
                  <code className="text-sm bg-muted px-2 py-1 rounded">
                    {account.key_prefix}...
                  </code>
                </TableCell>
                <TableCell>
                  <Badge variant={account.is_active ? "default" : "secondary"}>
                    {account.is_active ? "Active" : "Inactive"}
                  </Badge>
                </TableCell>
                <TableCell className="text-muted-foreground">
                  {account.last_used_at
                    ? new Date(account.last_used_at).toLocaleString()
                    : "Never"}
                </TableCell>
                <TableCell>
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                      <Button variant="ghost" size="icon" aria-label="Service account actions">
                        <MoreHorizontal className="h-4 w-4" />
                      </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end">
                      <DropdownMenuItem onClick={() => handleRotateKey(account.id)}>
                        <RefreshCw className="h-4 w-4 mr-2" />
                        Rotate Key
                      </DropdownMenuItem>
                      <DropdownMenuItem
                        onClick={() => handleDelete(account.id)}
                        className="text-red-600"
                      >
                        <Trash2 className="h-4 w-4 mr-2" />
                        Delete
                      </DropdownMenuItem>
                    </DropdownMenuContent>
                  </DropdownMenu>
                </TableCell>
              </TableRow>
            ))}
            {accounts.length === 0 && (
              <TableRow>
                <TableCell colSpan={5} className="text-center py-8 text-muted-foreground">
                  No service accounts found
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </div>

      <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
        <DialogContent className="max-w-3xl max-h-[90vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>
              {newApiKey ? "API Key Created" : "Create Service Account"}
            </DialogTitle>
            <DialogDescription>
              {newApiKey
                ? "Copy this API key now. You won't be able to see it again."
                : "Create a service account for programmatic access"}
            </DialogDescription>
          </DialogHeader>

          {newApiKey ? (
            <div className="space-y-4 py-4">
              <Alert>
                <Key className="h-4 w-4" />
                <AlertDescription>
                  Make sure to copy this API key. You won't be able to see it again!
                </AlertDescription>
              </Alert>
              <div className="flex items-center gap-2">
                <code className="flex-1 p-3 bg-muted rounded-lg text-sm font-mono break-all">
                  {newApiKey}
                </code>
                <Button variant="outline" size="icon" onClick={copyToClipboard} aria-label="Copy API key">
                  {copied ? (
                    <Check className="h-4 w-4 text-green-500" />
                  ) : (
                    <Copy className="h-4 w-4" />
                  )}
                </Button>
              </div>
            </div>
          ) : (
            <div className="space-y-4 py-4">
              <div className="grid grid-cols-2 gap-4">
                <div className="space-y-2">
                  <Label htmlFor="name">Name</Label>
                  <Input
                    id="name"
                    value={formData.name}
                    onChange={(e) => setFormData({ ...formData, name: e.target.value })}
                    placeholder="CI/CD Pipeline"
                  />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="description">Description</Label>
                  <Input
                    id="description"
                    value={formData.description}
                    onChange={(e) => setFormData({ ...formData, description: e.target.value })}
                    placeholder="Used for automated deployments"
                  />
                </div>
              </div>
              <div className="space-y-2">
                <Label htmlFor="role">Role (optional)</Label>
                <Select
                  value={formData.role_id || "_none"}
                  onValueChange={(value) => setFormData({ ...formData, role_id: value === "_none" ? "" : value })}
                >
                  <SelectTrigger>
                    <SelectValue placeholder="Select a role" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="_none">No role</SelectItem>
                    {roles.map((role) => (
                      <SelectItem key={role.id} value={role.id}>
                        {role.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-2">
                <Label>Permissions</Label>
                <PermissionMatrix
                  permissions={formData.permissions}
                  onChange={(permissions) => setFormData({ ...formData, permissions })}
                />
              </div>
            </div>
          )}

          <DialogFooter>
            <Button variant="outline" onClick={() => setDialogOpen(false)}>
              {newApiKey ? "Close" : "Cancel"}
            </Button>
            {!newApiKey && (
              <Button onClick={handleCreate} disabled={saving || !formData.name}>
                {saving && <Loader2 className="h-4 w-4 mr-2 animate-spin" />}
                Create Service Account
              </Button>
            )}
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
