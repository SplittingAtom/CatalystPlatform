"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  ArrowLeft,
  Plus,
  RefreshCw,
  Shield,
  ShieldCheck,
  ShieldX,
  Trash2,
  Pencil,
  History,
} from "lucide-react";
import { AppMenu } from "@/components/app-menu";
import { ThemeToggle } from "@/components/theme-toggle";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Switch } from "@/components/ui/switch";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "@/components/ui/tabs";
import {
  listPolicies,
  createPolicy,
  updatePolicy,
  deletePolicy,
  getAuditLog,
  invalidateCache,
} from "@/lib/data-policies-api";
import type {
  DataPolicy,
  PolicyCreate,
  AuditEntry,
} from "@/types/data-policies";

const EMPTY_POLICY: PolicyCreate = {
  name: "",
  description: "",
  policy_type: "access",
  catalog_pattern: "*",
  namespace_pattern: "*",
  table_pattern: "*",
  effect: "deny",
  priority: 0,
  is_enabled: true,
  group_ids: [],
  user_ids: [],
};

export default function DataPoliciesPage() {
  const [policies, setPolicies] = useState<DataPolicy[]>([]);
  const [auditEntries, setAuditEntries] = useState<AuditEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [editingPolicy, setEditingPolicy] = useState<DataPolicy | null>(null);
  const [formData, setFormData] = useState<PolicyCreate>({ ...EMPTY_POLICY });
  const [saving, setSaving] = useState(false);

  const loadPolicies = useCallback(async () => {
    setLoading(true);
    setError(null);
    const result = await listPolicies();
    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      setPolicies(result.data.policies);
    }
    setLoading(false);
  }, []);

  const loadAudit = useCallback(async () => {
    const result = await getAuditLog({ limit: 50 });
    if (result.data) {
      setAuditEntries(result.data.entries);
    }
  }, []);

  useEffect(() => {
    loadPolicies();
    loadAudit();
  }, [loadPolicies, loadAudit]);

  const handleCreate = () => {
    setEditingPolicy(null);
    setFormData({ ...EMPTY_POLICY });
    setDialogOpen(true);
  };

  const handleEdit = (policy: DataPolicy) => {
    setEditingPolicy(policy);
    setFormData({
      name: policy.name,
      description: policy.description || "",
      policy_type: "access",
      catalog_pattern: policy.catalog_pattern,
      namespace_pattern: policy.namespace_pattern,
      table_pattern: policy.table_pattern,
      effect: policy.effect,
      priority: policy.priority,
      is_enabled: policy.is_enabled,
      group_ids: policy.principals
        .filter((p) => p.group_id)
        .map((p) => p.group_id!),
      user_ids: policy.principals
        .filter((p) => p.user_id)
        .map((p) => p.user_id!),
    });
    setDialogOpen(true);
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      if (editingPolicy) {
        const result = await updatePolicy(editingPolicy.id, {
          name: formData.name,
          description: formData.description || undefined,
          catalog_pattern: formData.catalog_pattern,
          namespace_pattern: formData.namespace_pattern,
          table_pattern: formData.table_pattern,
          effect: formData.effect,
          priority: formData.priority,
          is_enabled: formData.is_enabled,
          group_ids: formData.group_ids,
          user_ids: formData.user_ids,
        });
        if (result.error) {
          setError(result.error);
          return;
        }
      } else {
        const result = await createPolicy(formData);
        if (result.error) {
          setError(result.error);
          return;
        }
      }
      setDialogOpen(false);
      loadPolicies();
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (id: string) => {
    if (!confirm("Are you sure you want to delete this policy?")) return;
    const result = await deletePolicy(id);
    if (result.error) {
      setError(result.error);
    } else {
      loadPolicies();
    }
  };

  const handleInvalidateCache = async () => {
    const result = await invalidateCache();
    if (result.error) {
      setError(result.error);
    }
  };

  const updateForm = (field: string, value: unknown) => {
    setFormData((prev) => ({ ...prev, [field]: value }));
  };

  return (
    <div className="h-screen flex flex-col bg-background">
      <header className="border-b flex-shrink-0">
        <div className="px-4 py-3 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <AppMenu />
          </div>
          <div className="flex items-center gap-4">
            <ThemeToggle />
          </div>
        </div>
      </header>

      <main className="flex-1 overflow-auto p-6">
        <div className="max-w-6xl mx-auto">
          <Link
            href="/configurations"
            className="inline-flex items-center gap-2 text-sm text-muted-foreground hover:text-foreground mb-6"
          >
            <ArrowLeft className="h-4 w-4" />
            Back to Configurations
          </Link>

          <div className="flex items-center justify-between mb-6">
            <div className="flex items-center gap-3">
              <Shield className="h-8 w-8 text-primary" />
              <div>
                <h1 className="text-2xl font-bold">Data Policies</h1>
                <p className="text-muted-foreground">
                  Fine-grained access control for Iceberg tables
                </p>
              </div>
            </div>
            <div className="flex items-center gap-2">
              <Button variant="outline" size="sm" onClick={handleInvalidateCache}>
                <RefreshCw className="h-4 w-4 mr-1" />
                Clear Cache
              </Button>
              <Button size="sm" onClick={handleCreate}>
                <Plus className="h-4 w-4 mr-1" />
                New Policy
              </Button>
            </div>
          </div>

          {error && (
            <div className="mb-4 p-3 bg-destructive/10 text-destructive rounded-md text-sm">
              {error}
              <button
                className="ml-2 underline"
                onClick={() => setError(null)}
              >
                Dismiss
              </button>
            </div>
          )}

          <Tabs defaultValue="policies">
            <TabsList>
              <TabsTrigger value="policies">
                <Shield className="h-4 w-4 mr-1" />
                Policies
              </TabsTrigger>
              <TabsTrigger value="audit">
                <History className="h-4 w-4 mr-1" />
                Audit Log
              </TabsTrigger>
            </TabsList>

            <TabsContent value="policies">
              <Card>
                <CardHeader>
                  <CardTitle>Access Policies</CardTitle>
                  <CardDescription>
                    Define which users and groups can access specific tables.
                    No policy = full access (allow-all). Policies only restrict.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  {loading ? (
                    <div className="text-center py-8 text-muted-foreground">
                      Loading policies...
                    </div>
                  ) : policies.length === 0 ? (
                    <div className="text-center py-8 text-muted-foreground">
                      No policies defined. All tables are accessible to everyone.
                    </div>
                  ) : (
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Name</TableHead>
                          <TableHead>Resource Pattern</TableHead>
                          <TableHead>Effect</TableHead>
                          <TableHead>Priority</TableHead>
                          <TableHead>Status</TableHead>
                          <TableHead>Principals</TableHead>
                          <TableHead className="w-[100px]">Actions</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {policies.map((policy) => (
                          <TableRow key={policy.id}>
                            <TableCell>
                              <div>
                                <div className="font-medium">{policy.name}</div>
                                {policy.description && (
                                  <div className="text-xs text-muted-foreground">
                                    {policy.description}
                                  </div>
                                )}
                              </div>
                            </TableCell>
                            <TableCell>
                              <code className="text-xs bg-muted px-1 py-0.5 rounded">
                                {policy.catalog_pattern}.{policy.namespace_pattern}.{policy.table_pattern}
                              </code>
                            </TableCell>
                            <TableCell>
                              {policy.effect === "deny" ? (
                                <Badge variant="destructive" className="gap-1">
                                  <ShieldX className="h-3 w-3" />
                                  Deny
                                </Badge>
                              ) : (
                                <Badge variant="default" className="gap-1 bg-green-600">
                                  <ShieldCheck className="h-3 w-3" />
                                  Allow
                                </Badge>
                              )}
                            </TableCell>
                            <TableCell>{policy.priority}</TableCell>
                            <TableCell>
                              <Badge variant={policy.is_enabled ? "default" : "secondary"}>
                                {policy.is_enabled ? "Enabled" : "Disabled"}
                              </Badge>
                            </TableCell>
                            <TableCell>
                              <span className="text-xs text-muted-foreground">
                                {policy.principals.length} assigned
                              </span>
                            </TableCell>
                            <TableCell>
                              <div className="flex items-center gap-1">
                                <Button
                                  variant="ghost"
                                  size="icon"
                                  onClick={() => handleEdit(policy)}
                                >
                                  <Pencil className="h-4 w-4" />
                                </Button>
                                <Button
                                  variant="ghost"
                                  size="icon"
                                  onClick={() => handleDelete(policy.id)}
                                >
                                  <Trash2 className="h-4 w-4 text-destructive" />
                                </Button>
                              </div>
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  )}
                </CardContent>
              </Card>
            </TabsContent>

            <TabsContent value="audit">
              <Card>
                <CardHeader>
                  <CardTitle>Evaluation Audit Log</CardTitle>
                  <CardDescription>
                    Recent policy evaluation results showing access decisions.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  {auditEntries.length === 0 ? (
                    <div className="text-center py-8 text-muted-foreground">
                      No audit entries yet.
                    </div>
                  ) : (
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Time</TableHead>
                          <TableHead>User</TableHead>
                          <TableHead>Table</TableHead>
                          <TableHead>Decision</TableHead>
                          <TableHead>Policy</TableHead>
                          <TableHead>Reason</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {auditEntries.map((entry) => (
                          <TableRow key={entry.id}>
                            <TableCell className="text-xs">
                              {new Date(entry.evaluated_at).toLocaleString()}
                            </TableCell>
                            <TableCell className="text-sm">
                              {entry.user_email || entry.user_id}
                            </TableCell>
                            <TableCell>
                              <code className="text-xs bg-muted px-1 py-0.5 rounded">
                                {entry.table_identifier}
                              </code>
                            </TableCell>
                            <TableCell>
                              {entry.effect === "deny" ? (
                                <Badge variant="destructive">Denied</Badge>
                              ) : (
                                <Badge variant="default" className="bg-green-600">
                                  Allowed
                                </Badge>
                              )}
                            </TableCell>
                            <TableCell className="text-sm">
                              {entry.policy_name || "—"}
                            </TableCell>
                            <TableCell className="text-xs text-muted-foreground max-w-[200px] truncate">
                              {entry.reason || "—"}
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  )}
                </CardContent>
              </Card>
            </TabsContent>
          </Tabs>
        </div>
      </main>

      {/* Create/Edit Policy Dialog */}
      <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
        <DialogContent className="max-w-lg">
          <DialogHeader>
            <DialogTitle>
              {editingPolicy ? "Edit Policy" : "Create Policy"}
            </DialogTitle>
            <DialogDescription>
              Define table-level access control rules.
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-4 py-2">
            <div className="space-y-2">
              <Label htmlFor="name">Policy Name</Label>
              <Input
                id="name"
                value={formData.name}
                onChange={(e) => updateForm("name", e.target.value)}
                placeholder="e.g., deny-pii-tables"
              />
            </div>

            <div className="space-y-2">
              <Label htmlFor="description">Description</Label>
              <Textarea
                id="description"
                value={formData.description || ""}
                onChange={(e) => updateForm("description", e.target.value)}
                placeholder="What does this policy do?"
                rows={2}
              />
            </div>

            <div className="grid grid-cols-3 gap-3">
              <div className="space-y-2">
                <Label htmlFor="catalog">Catalog Pattern</Label>
                <Input
                  id="catalog"
                  value={formData.catalog_pattern}
                  onChange={(e) => updateForm("catalog_pattern", e.target.value)}
                  placeholder="*"
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="namespace">Namespace Pattern</Label>
                <Input
                  id="namespace"
                  value={formData.namespace_pattern}
                  onChange={(e) => updateForm("namespace_pattern", e.target.value)}
                  placeholder="*"
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="table">Table Pattern</Label>
                <Input
                  id="table"
                  value={formData.table_pattern}
                  onChange={(e) => updateForm("table_pattern", e.target.value)}
                  placeholder="*"
                />
              </div>
            </div>

            <p className="text-xs text-muted-foreground">
              Use <code>*</code> to match all, or <code>prefix*</code> for prefix matching.
              Example: <code>baseball.mlb_*.batting</code>
            </p>

            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-2">
                <Label>Effect</Label>
                <Select
                  value={formData.effect}
                  onValueChange={(v) => updateForm("effect", v)}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="deny">Deny</SelectItem>
                    <SelectItem value="allow">Allow</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-2">
                <Label htmlFor="priority">Priority</Label>
                <Input
                  id="priority"
                  type="number"
                  value={formData.priority}
                  onChange={(e) => updateForm("priority", parseInt(e.target.value) || 0)}
                />
                <p className="text-xs text-muted-foreground">Higher = evaluated first</p>
              </div>
            </div>

            <div className="flex items-center gap-2">
              <Switch
                checked={formData.is_enabled}
                onCheckedChange={(v) => updateForm("is_enabled", v)}
              />
              <Label>Enabled</Label>
            </div>
          </div>

          <DialogFooter>
            <Button variant="outline" onClick={() => setDialogOpen(false)}>
              Cancel
            </Button>
            <Button onClick={handleSave} disabled={saving || !formData.name}>
              {saving ? "Saving..." : editingPolicy ? "Update" : "Create"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
