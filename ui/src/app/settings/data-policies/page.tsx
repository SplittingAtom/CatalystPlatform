"use client";

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import {
  ArrowLeft,
  EyeOff,
  Filter,
  Plus,
  RefreshCw,
  Shield,
  ShieldCheck,
  ShieldX,
  Trash2,
  Pencil,
  History,
  Search,
  Users,
} from "lucide-react";
import { AppMenu } from "@/components/app-menu";
import { ThemeToggle } from "@/components/theme-toggle";
import { useAuth } from "@/components/auth/auth-provider";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Switch } from "@/components/ui/switch";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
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
import { listGroups } from "@/lib/api";
import type {
  DataPolicy,
  PolicyCreate,
  AuditEntry,
  MaskingFunction,
} from "@/types/data-policies";
import type { GroupSummary } from "@/types/auth";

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
  masking_columns: [],
  masking_function: undefined,
  masking_config: {},
  filter_expression: undefined,
};

export default function DataPoliciesPage() {
  return (
    <Suspense fallback={<div className="h-screen flex items-center justify-center text-muted-foreground">Loading...</div>}>
      <DataPoliciesContent />
    </Suspense>
  );
}

function DataPoliciesContent() {
  const { isLoading: authLoading, canRead: userCanRead, canWrite: userCanWrite } = useAuth();
  const searchParams = useSearchParams();
  const prefillApplied = useRef(false);
  const [policies, setPolicies] = useState<DataPolicy[]>([]);
  const [auditEntries, setAuditEntries] = useState<AuditEntry[]>([]);
  const [groups, setGroups] = useState<GroupSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [editingPolicy, setEditingPolicy] = useState<DataPolicy | null>(null);
  const [formData, setFormData] = useState<PolicyCreate>({ ...EMPTY_POLICY });
  const [saving, setSaving] = useState(false);

  // Audit log filters
  const [auditUserFilter, setAuditUserFilter] = useState("");
  const [auditTableFilter, setAuditTableFilter] = useState("");

  const groupMap = useMemo(() => {
    const map: Record<string, string> = {};
    for (const g of groups) {
      map[g.id] = g.name;
    }
    return map;
  }, [groups]);

  const loadGroups = useCallback(async () => {
    const result = await listGroups();
    if (result.data) {
      setGroups(result.data.groups);
    }
  }, []);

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

  const loadAudit = useCallback(async (userFilter?: string, tableFilter?: string) => {
    const result = await getAuditLog({
      limit: 50,
      user_id: userFilter || undefined,
      table: tableFilter || undefined,
    });
    if (result.data) {
      setAuditEntries(result.data.entries);
    }
  }, []);

  useEffect(() => {
    if (authLoading) return;
    loadPolicies();
    loadAudit();
    loadGroups();
  }, [authLoading, loadPolicies, loadAudit, loadGroups]);

  // Auto-open create dialog when ?create=true is present with pre-filled patterns
  useEffect(() => {
    if (authLoading || prefillApplied.current) return;
    if (searchParams.get("create") !== "true") return;
    prefillApplied.current = true;

    const catalog = searchParams.get("catalog") || "*";
    const namespace = searchParams.get("namespace") || "*";
    const table = searchParams.get("table") || "*";

    setEditingPolicy(null);
    setFormData({
      ...EMPTY_POLICY,
      catalog_pattern: catalog,
      namespace_pattern: namespace,
      table_pattern: table,
    });
    setDialogOpen(true);
  }, [authLoading, searchParams]);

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
      policy_type: policy.policy_type,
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
      masking_columns: policy.masking_columns || [],
      masking_function: policy.masking_function,
      masking_config: policy.masking_config || {},
      filter_expression: policy.filter_expression || undefined,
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
          ...(formData.policy_type === "masking" && {
            masking_columns: formData.masking_columns,
            masking_function: formData.masking_function,
            masking_config: formData.masking_config,
          }),
          ...(formData.policy_type === "row_filter" && {
            filter_expression: formData.filter_expression,
          }),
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

  const toggleGroupId = (groupId: string) => {
    setFormData((prev) => {
      const current = prev.group_ids;
      const next = current.includes(groupId)
        ? current.filter((id) => id !== groupId)
        : [...current, groupId];
      return { ...prev, group_ids: next };
    });
  };

  const handleAuditRefresh = () => {
    loadAudit(auditUserFilter, auditTableFilter);
  };

  const formatUserId = (userId: string) => {
    if (userId.length > 12) {
      return userId.slice(0, 8) + "...";
    }
    return userId;
  };

  const renderPrincipalBadges = (policy: DataPolicy) => {
    const groupPrincipals = policy.principals.filter((p) => p.group_id);
    const userPrincipals = policy.principals.filter((p) => p.user_id);

    if (groupPrincipals.length === 0 && userPrincipals.length === 0) {
      return (
        <span className="text-xs text-muted-foreground italic">
          Everyone
        </span>
      );
    }

    return (
      <div className="flex flex-wrap gap-1">
        {groupPrincipals.map((p) => (
          <Badge key={p.id} variant="outline" className="text-xs gap-1">
            <Users className="h-3 w-3" />
            {groupMap[p.group_id!] || formatUserId(p.group_id!)}
          </Badge>
        ))}
        {userPrincipals.map((p) => (
          <Badge key={p.id} variant="secondary" className="text-xs">
            {formatUserId(p.user_id!)}
          </Badge>
        ))}
      </div>
    );
  };

  const hasReadAccess = userCanRead("shield");
  const hasWriteAccess = userCanWrite("shield");

  if (!authLoading && !hasReadAccess) {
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
        <main className="flex-1 flex items-center justify-center">
          <div className="text-center space-y-3">
            <ShieldX className="h-12 w-12 text-muted-foreground mx-auto" />
            <h2 className="text-xl font-semibold">Access Denied</h2>
            <p className="text-muted-foreground max-w-md">
              You need <strong>shield:reader</strong> permission to view Data Policies.
              Contact your administrator to request access.
            </p>
            <Link
              href="/"
              className="inline-flex items-center gap-2 text-sm text-primary hover:underline mt-4"
            >
              <ArrowLeft className="h-4 w-4" />
              Back to Home
            </Link>
          </div>
        </main>
      </div>
    );
  }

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
            {hasWriteAccess && (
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
            )}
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
                  <CardTitle>Data Policies</CardTitle>
                  <CardDescription>
                    Access policies control who can access tables. Masking policies
                    mask sensitive columns. Row filter policies restrict which rows are visible.
                    No policy = full access.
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
                          <TableHead>Type</TableHead>
                          <TableHead>Resource Pattern</TableHead>
                          <TableHead>Effect</TableHead>
                          <TableHead>Priority</TableHead>
                          <TableHead>Status</TableHead>
                          <TableHead>Principals</TableHead>
                          {hasWriteAccess && <TableHead className="w-[100px]">Actions</TableHead>}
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
                              {policy.policy_type === "masking" ? (
                                <div>
                                  <Badge variant="outline" className="gap-1 text-purple-600 border-purple-300">
                                    <EyeOff className="h-3 w-3" />
                                    Masking
                                  </Badge>
                                  {policy.masking_columns?.length > 0 && (
                                    <div className="text-xs text-muted-foreground mt-1">
                                      {policy.masking_columns.join(", ")} ({policy.masking_function})
                                    </div>
                                  )}
                                </div>
                              ) : policy.policy_type === "row_filter" ? (
                                <div>
                                  <Badge variant="outline" className="gap-1 text-blue-600 border-blue-300">
                                    <Filter className="h-3 w-3" />
                                    Row Filter
                                  </Badge>
                                  {policy.filter_expression && (
                                    <div className="text-xs text-muted-foreground mt-1 max-w-[200px] truncate" title={policy.filter_expression}>
                                      {policy.filter_expression}
                                    </div>
                                  )}
                                </div>
                              ) : (
                                <Badge variant="outline" className="gap-1">
                                  <Shield className="h-3 w-3" />
                                  Access
                                </Badge>
                              )}
                            </TableCell>
                            <TableCell>
                              <code className="text-xs bg-muted px-1 py-0.5 rounded">
                                {policy.catalog_pattern}.{policy.namespace_pattern}.{policy.table_pattern}
                              </code>
                            </TableCell>
                            <TableCell>
                              {(policy.policy_type === "masking" || policy.policy_type === "row_filter") ? (
                                <span className="text-xs text-muted-foreground">&mdash;</span>
                              ) : policy.effect === "deny" ? (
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
                              {renderPrincipalBadges(policy)}
                            </TableCell>
                            {hasWriteAccess && (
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
                            )}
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
                  <div className="flex items-center gap-3 mb-4">
                    <div className="flex items-center gap-2 flex-1">
                      <Search className="h-4 w-4 text-muted-foreground" />
                      <Input
                        placeholder="Filter by user ID..."
                        value={auditUserFilter}
                        onChange={(e) => setAuditUserFilter(e.target.value)}
                        className="max-w-[220px] h-8 text-sm"
                      />
                      <Input
                        placeholder="Filter by table..."
                        value={auditTableFilter}
                        onChange={(e) => setAuditTableFilter(e.target.value)}
                        className="max-w-[220px] h-8 text-sm"
                      />
                    </div>
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={handleAuditRefresh}
                    >
                      <RefreshCw className="h-3.5 w-3.5 mr-1" />
                      Refresh
                    </Button>
                  </div>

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
                          <TableHead>IP Address</TableHead>
                          <TableHead>Reason</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {auditEntries.map((entry) => (
                          <TableRow key={entry.id}>
                            <TableCell className="text-xs">
                              {new Date(entry.evaluated_at).toLocaleString()}
                            </TableCell>
                            <TableCell className="text-sm" title={entry.user_id}>
                              {entry.user_email || formatUserId(entry.user_id)}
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
                              {entry.policy_name || "\u2014"}
                            </TableCell>
                            <TableCell className="text-xs text-muted-foreground font-mono">
                              {entry.ip_address || "\u2014"}
                            </TableCell>
                            <TableCell className="text-xs text-muted-foreground max-w-[200px] truncate">
                              {entry.reason || "\u2014"}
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
              Define access control or column masking rules for tables.
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-4 py-2">
            {/* Policy Type Selector (disabled in edit mode — type is immutable) */}
            <div className="space-y-2">
              <Label>Policy Type</Label>
              <div className="flex gap-2">
                <Button
                  type="button"
                  variant={formData.policy_type === "access" ? "default" : "outline"}
                  size="sm"
                  className="gap-1"
                  disabled={!!editingPolicy}
                  onClick={() => {
                    updateForm("policy_type", "access");
                    updateForm("masking_columns", []);
                    updateForm("masking_function", undefined);
                    updateForm("masking_config", {});
                  }}
                >
                  <Shield className="h-3.5 w-3.5" />
                  Access
                </Button>
                <Button
                  type="button"
                  variant={formData.policy_type === "masking" ? "default" : "outline"}
                  size="sm"
                  className="gap-1"
                  disabled={!!editingPolicy}
                  onClick={() => {
                    updateForm("policy_type", "masking");
                    updateForm("effect", "allow");
                    updateForm("filter_expression", undefined);
                  }}
                >
                  <EyeOff className="h-3.5 w-3.5" />
                  Masking
                </Button>
                <Button
                  type="button"
                  variant={formData.policy_type === "row_filter" ? "default" : "outline"}
                  size="sm"
                  className="gap-1"
                  disabled={!!editingPolicy}
                  onClick={() => {
                    updateForm("policy_type", "row_filter");
                    updateForm("effect", "allow");
                    updateForm("masking_columns", []);
                    updateForm("masking_function", undefined);
                    updateForm("masking_config", {});
                  }}
                >
                  <Filter className="h-3.5 w-3.5" />
                  Row Filter
                </Button>
              </div>
              <p className="text-xs text-muted-foreground">
                {editingPolicy
                  ? "Policy type cannot be changed after creation."
                  : formData.policy_type === "access"
                    ? "Control who can access specific tables (allow/deny)."
                    : formData.policy_type === "masking"
                      ? "Mask sensitive columns in query results without blocking access."
                      : "Restrict which rows users can see by injecting WHERE clauses."}
              </p>
            </div>

            <div className="space-y-2">
              <Label htmlFor="name">Policy Name</Label>
              <Input
                id="name"
                value={formData.name}
                onChange={(e) => updateForm("name", e.target.value)}
                placeholder={formData.policy_type === "masking" ? "e.g., mask-ssn-columns" : "e.g., deny-pii-tables"}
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

            {/* Masking-specific fields */}
            {formData.policy_type === "masking" && (
              <>
                <div className="space-y-2">
                  <Label htmlFor="masking_columns">Columns to Mask</Label>
                  <Input
                    id="masking_columns"
                    value={(formData.masking_columns || []).join(", ")}
                    onChange={(e) =>
                      updateForm(
                        "masking_columns",
                        e.target.value
                          .split(",")
                          .map((s) => s.trim())
                          .filter(Boolean)
                          .filter((col) => /^[a-zA-Z_][a-zA-Z0-9_.]*$/.test(col) && col.length <= 255)
                      )
                    }
                    placeholder="e.g., ssn, email, salary"
                  />
                  <p className="text-xs text-muted-foreground">
                    Comma-separated column names (case-insensitive match on result columns).
                  </p>
                </div>

                <div className="grid grid-cols-2 gap-3">
                  <div className="space-y-2">
                    <Label>Masking Function</Label>
                    <Select
                      value={formData.masking_function || ""}
                      onValueChange={(v) => updateForm("masking_function", v as MaskingFunction)}
                    >
                      <SelectTrigger>
                        <SelectValue placeholder="Select function..." />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="redact">Redact (***)</SelectItem>
                        <SelectItem value="hash">Hash (SHA-256)</SelectItem>
                        <SelectItem value="nullify">Nullify (null)</SelectItem>
                        <SelectItem value="partial">Partial (show last N)</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                  {formData.masking_function === "partial" && (
                    <div className="space-y-2">
                      <Label htmlFor="show_last">Show Last N Characters</Label>
                      <Input
                        id="show_last"
                        type="number"
                        value={formData.masking_config?.show_last ?? 4}
                        onChange={(e) =>
                          updateForm("masking_config", {
                            ...formData.masking_config,
                            show_last: parseInt(e.target.value) || 4,
                          })
                        }
                        min={1}
                        max={20}
                      />
                    </div>
                  )}
                </div>
              </>
            )}

            {/* Row filter-specific fields */}
            {formData.policy_type === "row_filter" && (
              <div className="space-y-2">
                <Label htmlFor="filter_expression">Filter Expression</Label>
                <Textarea
                  id="filter_expression"
                  value={formData.filter_expression || ""}
                  onChange={(e) => updateForm("filter_expression", e.target.value)}
                  placeholder="e.g., dept = 'engineering' AND active = true"
                  rows={3}
                  className="font-mono text-sm"
                />
                <p className="text-xs text-muted-foreground">
                  SQL WHERE clause expression. Supports variables:{" "}
                  <code className="bg-muted px-1 rounded">{"${user.id}"}</code>,{" "}
                  <code className="bg-muted px-1 rounded">{"${user.email}"}</code>,{" "}
                  <code className="bg-muted px-1 rounded">{"${user.groups}"}</code>
                </p>
              </div>
            )}

            {/* Effect selector (only for access policies) */}
            {formData.policy_type === "access" && (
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
            )}

            {/* Priority for masking and row_filter policies */}
            {(formData.policy_type === "masking" || formData.policy_type === "row_filter") && (
              <div className="space-y-2">
                <Label htmlFor="priority-masking">Priority</Label>
                <Input
                  id="priority-masking"
                  type="number"
                  value={formData.priority}
                  onChange={(e) => updateForm("priority", parseInt(e.target.value) || 0)}
                />
                <p className="text-xs text-muted-foreground">
                  Higher = evaluated first. For each column, the highest-priority policy wins.
                </p>
              </div>
            )}

            <div className="space-y-2">
              <Label>Assign to Groups</Label>
              <div className="border rounded-md p-3 max-h-[160px] overflow-y-auto space-y-2">
                {groups.length === 0 ? (
                  <p className="text-sm text-muted-foreground">No groups available</p>
                ) : (
                  groups.map((group) => (
                    <label
                      key={group.id}
                      className="flex items-center gap-2 cursor-pointer hover:bg-muted/50 rounded px-1 py-0.5"
                    >
                      <Checkbox
                        checked={formData.group_ids.includes(group.id)}
                        onCheckedChange={() => toggleGroupId(group.id)}
                      />
                      <span className="text-sm">{group.name}</span>
                      {group.role_name && (
                        <span className="text-xs text-muted-foreground ml-auto">
                          {group.role_name}
                        </span>
                      )}
                    </label>
                  ))
                )}
              </div>
              <p className="text-xs text-muted-foreground">
                Leave empty to apply to everyone
              </p>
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
            <Button
              onClick={handleSave}
              disabled={
                saving ||
                !formData.name ||
                (formData.policy_type === "masking" &&
                  (!formData.masking_columns?.length || !formData.masking_function)) ||
                (formData.policy_type === "row_filter" &&
                  !formData.filter_expression?.trim())
              }
            >
              {saving ? "Saving..." : editingPolicy ? "Update" : "Create"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
