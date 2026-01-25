"use client";

import { useState, useEffect, useCallback } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  ArrowLeft,
  Check,
  Copy,
  Key,
  Loader2,
  MoreHorizontal,
  Pencil,
  Plus,
  RefreshCw,
  Shield,
  ShieldAlert,
  Trash2,
  UserPlus,
  Users,
} from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ThemeToggle } from "@/components/theme-toggle";
import { AppMenu } from "@/components/app-menu";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Checkbox } from "@/components/ui/checkbox";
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
import { useAuth } from "@/components/auth/auth-provider";
import { RequireSuperAdmin } from "@/components/auth/permission-gate";
import {
  listUsers,
  createUser,
  updateUser,
  deleteUser,
  listRoles,
  createRole,
  updateRole,
  deleteRole,
  listGroups,
  createGroup,
  updateGroup,
  deleteGroup,
  listServiceAccounts,
  createServiceAccount,
  rotateServiceAccountKey,
  deleteServiceAccount,
} from "@/lib/api";
import type {
  UserSummary,
  Role,
  GroupSummary,
  ServiceAccount,
  Permission,
  Module,
  AccessLevel,
} from "@/types/auth";

const MODULES: Module[] = [
  "catalog",
  "ingestion",
  "wrangling",
  "query",
  "bi",
  "logs",
  "scheduler",
  "configurations",
  "user_management",
];

const ACCESS_LEVELS: AccessLevel[] = ["none", "reader", "contributor"];

const MODULE_DISPLAY_NAMES: Record<Module, string> = {
  catalog: "Catalog",
  ingestion: "Ingestion",
  wrangling: "Wrangling",
  query: "Query",
  bi: "Insights",
  logs: "Logs",
  scheduler: "Scheduler",
  configurations: "Configurations",
  user_management: "User Management",
};

function PermissionMatrix({
  permissions,
  onChange,
  disabled = false,
}: {
  permissions: Permission[];
  onChange: (permissions: Permission[]) => void;
  disabled?: boolean;
}) {
  const getAccess = (module: Module): AccessLevel => {
    const perm = permissions.find((p) => p.module === module);
    return perm?.access || "none";
  };

  const setAccess = (module: Module, access: AccessLevel) => {
    const newPermissions = permissions.filter((p) => p.module !== module);
    if (access !== "none") {
      newPermissions.push({ module, access });
    }
    onChange(newPermissions);
  };

  return (
    <div className="border rounded-lg overflow-hidden">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead className="w-[200px]">Module</TableHead>
            {ACCESS_LEVELS.map((level) => (
              <TableHead key={level} className="text-center capitalize w-[100px]">
                {level}
              </TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          {MODULES.map((module) => (
            <TableRow key={module}>
              <TableCell className="font-medium">
                {MODULE_DISPLAY_NAMES[module]}
              </TableCell>
              {ACCESS_LEVELS.map((level) => (
                <TableCell key={level} className="text-center">
                  <Checkbox
                    checked={getAccess(module) === level}
                    onCheckedChange={() => setAccess(module, level)}
                    disabled={disabled}
                  />
                </TableCell>
              ))}
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

function UsersTab() {
  const [users, setUsers] = useState<UserSummary[]>([]);
  const [roles, setRoles] = useState<Role[]>([]);
  const [loading, setLoading] = useState(true);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [editingUser, setEditingUser] = useState<UserSummary | null>(null);
  const [formData, setFormData] = useState({
    email: "",
    display_name: "",
    role_id: "",
    is_super_admin: false,
  });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [usersRes, rolesRes] = await Promise.all([listUsers(), listRoles()]);
      if (usersRes.data) setUsers(usersRes.data.users);
      if (rolesRes.data) setRoles(rolesRes.data.roles);
    } catch {
      setError("Failed to load users");
    }
    setLoading(false);
  }, []);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const openCreateDialog = () => {
    setEditingUser(null);
    setFormData({ email: "", display_name: "", role_id: "", is_super_admin: false });
    setDialogOpen(true);
    setError(null);
  };

  const openEditDialog = (user: UserSummary) => {
    setEditingUser(user);
    const userRole = roles.find((r) => r.name === user.role_name);
    setFormData({
      email: user.email,
      display_name: user.display_name || "",
      role_id: userRole?.id || "",
      is_super_admin: user.is_super_admin,
    });
    setDialogOpen(true);
    setError(null);
  };

  const handleSave = async () => {
    setSaving(true);
    setError(null);
    try {
      if (editingUser) {
        await updateUser(editingUser.id, {
          display_name: formData.display_name || undefined,
          role_id: formData.role_id || undefined,
          is_super_admin: formData.is_super_admin,
        });
      } else {
        await createUser({
          email: formData.email,
          display_name: formData.display_name || undefined,
          role_id: formData.role_id || undefined,
          is_super_admin: formData.is_super_admin,
        });
      }
      setDialogOpen(false);
      loadData();
    } catch {
      setError("Failed to save user");
    }
    setSaving(false);
  };

  const handleDelete = async (userId: string) => {
    if (!confirm("Are you sure you want to delete this user?")) return;
    try {
      await deleteUser(userId);
      loadData();
    } catch {
      setError("Failed to delete user");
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
        <h3 className="text-lg font-medium">Users ({users.length})</h3>
        <Button onClick={openCreateDialog} size="sm">
          <Plus className="h-4 w-4 mr-2" />
          Add User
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
              <TableHead>Email</TableHead>
              <TableHead>Display Name</TableHead>
              <TableHead>Role</TableHead>
              <TableHead>Status</TableHead>
              <TableHead className="w-[50px]"></TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {users.map((user) => (
              <TableRow key={user.id}>
                <TableCell className="font-medium">{user.email}</TableCell>
                <TableCell>{user.display_name || "-"}</TableCell>
                <TableCell>
                  <div className="flex items-center gap-2">
                    {user.role_name || "No role"}
                    {user.is_super_admin && (
                      <Badge variant="secondary" className="text-xs">
                        Super Admin
                      </Badge>
                    )}
                  </div>
                </TableCell>
                <TableCell>
                  <Badge variant={user.is_active ? "default" : "secondary"}>
                    {user.is_active ? "Active" : "Inactive"}
                  </Badge>
                </TableCell>
                <TableCell>
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                      <Button variant="ghost" size="icon">
                        <MoreHorizontal className="h-4 w-4" />
                      </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end">
                      <DropdownMenuItem onClick={() => openEditDialog(user)}>
                        <Pencil className="h-4 w-4 mr-2" />
                        Edit
                      </DropdownMenuItem>
                      <DropdownMenuItem
                        onClick={() => handleDelete(user.id)}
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
            {users.length === 0 && (
              <TableRow>
                <TableCell colSpan={5} className="text-center py-8 text-muted-foreground">
                  No users found
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </div>

      <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{editingUser ? "Edit User" : "Add User"}</DialogTitle>
            <DialogDescription>
              {editingUser ? "Update user details" : "Create a new user account"}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-4 py-4">
            <div className="space-y-2">
              <Label htmlFor="email">Email</Label>
              <Input
                id="email"
                value={formData.email}
                onChange={(e) => setFormData({ ...formData, email: e.target.value })}
                disabled={!!editingUser}
                placeholder="user@example.com"
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="display_name">Display Name</Label>
              <Input
                id="display_name"
                value={formData.display_name}
                onChange={(e) => setFormData({ ...formData, display_name: e.target.value })}
                placeholder="John Doe"
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="role">Role</Label>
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
            <div className="flex items-center space-x-2">
              <Checkbox
                id="is_super_admin"
                checked={formData.is_super_admin}
                onCheckedChange={(checked) =>
                  setFormData({ ...formData, is_super_admin: checked === true })
                }
              />
              <Label htmlFor="is_super_admin">Super Admin</Label>
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setDialogOpen(false)}>
              Cancel
            </Button>
            <Button onClick={handleSave} disabled={saving || (!editingUser && !formData.email)}>
              {saving && <Loader2 className="h-4 w-4 mr-2 animate-spin" />}
              {editingUser ? "Save Changes" : "Create User"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function RolesTab() {
  const [roles, setRoles] = useState<Role[]>([]);
  const [loading, setLoading] = useState(true);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [editingRole, setEditingRole] = useState<Role | null>(null);
  const [formData, setFormData] = useState({
    name: "",
    description: "",
    is_default: false,
    permissions: [] as Permission[],
  });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const res = await listRoles();
      if (res.data) setRoles(res.data.roles);
    } catch {
      setError("Failed to load roles");
    }
    setLoading(false);
  }, []);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const openCreateDialog = () => {
    setEditingRole(null);
    setFormData({ name: "", description: "", is_default: false, permissions: [] });
    setDialogOpen(true);
    setError(null);
  };

  const openEditDialog = (role: Role) => {
    setEditingRole(role);
    setFormData({
      name: role.name,
      description: role.description || "",
      is_default: role.is_default,
      permissions: role.permissions,
    });
    setDialogOpen(true);
    setError(null);
  };

  const handleSave = async () => {
    setSaving(true);
    setError(null);
    try {
      if (editingRole) {
        await updateRole(editingRole.id, {
          name: formData.name,
          description: formData.description || undefined,
          is_default: formData.is_default,
          permissions: formData.permissions,
        });
      } else {
        await createRole({
          name: formData.name,
          description: formData.description || undefined,
          is_default: formData.is_default,
          permissions: formData.permissions,
        });
      }
      setDialogOpen(false);
      loadData();
    } catch {
      setError("Failed to save role");
    }
    setSaving(false);
  };

  const handleDelete = async (roleId: string) => {
    if (!confirm("Are you sure you want to delete this role?")) return;
    try {
      await deleteRole(roleId);
      loadData();
    } catch {
      setError("Failed to delete role");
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
        <h3 className="text-lg font-medium">Roles ({roles.length})</h3>
        <Button onClick={openCreateDialog} size="sm">
          <Plus className="h-4 w-4 mr-2" />
          Add Role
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
              <TableHead>Description</TableHead>
              <TableHead>Permissions</TableHead>
              <TableHead className="w-[50px]"></TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {roles.map((role) => (
              <TableRow key={role.id}>
                <TableCell className="font-medium">
                  <div className="flex items-center gap-2">
                    {role.name}
                    {role.is_default && (
                      <Badge variant="secondary" className="text-xs">
                        Default
                      </Badge>
                    )}
                  </div>
                </TableCell>
                <TableCell className="text-muted-foreground">
                  {role.description || "-"}
                </TableCell>
                <TableCell>
                  <div className="flex flex-wrap gap-1">
                    {role.permissions.slice(0, 3).map((p) => (
                      <Badge key={p.module} variant="outline" className="text-xs">
                        {p.module}: {p.access}
                      </Badge>
                    ))}
                    {role.permissions.length > 3 && (
                      <Badge variant="outline" className="text-xs">
                        +{role.permissions.length - 3} more
                      </Badge>
                    )}
                  </div>
                </TableCell>
                <TableCell>
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                      <Button variant="ghost" size="icon">
                        <MoreHorizontal className="h-4 w-4" />
                      </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end">
                      <DropdownMenuItem onClick={() => openEditDialog(role)}>
                        <Pencil className="h-4 w-4 mr-2" />
                        Edit
                      </DropdownMenuItem>
                      <DropdownMenuItem
                        onClick={() => handleDelete(role.id)}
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
            {roles.length === 0 && (
              <TableRow>
                <TableCell colSpan={4} className="text-center py-8 text-muted-foreground">
                  No roles found
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </div>

      <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
        <DialogContent className="max-w-3xl max-h-[90vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>{editingRole ? "Edit Role" : "Add Role"}</DialogTitle>
            <DialogDescription>
              {editingRole ? "Update role details and permissions" : "Create a new role with permissions"}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-4 py-4">
            <div className="grid grid-cols-2 gap-4">
              <div className="space-y-2">
                <Label htmlFor="name">Name</Label>
                <Input
                  id="name"
                  value={formData.name}
                  onChange={(e) => setFormData({ ...formData, name: e.target.value })}
                  placeholder="Data Engineer"
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="description">Description</Label>
                <Input
                  id="description"
                  value={formData.description}
                  onChange={(e) => setFormData({ ...formData, description: e.target.value })}
                  placeholder="Full access to data engineering tools"
                />
              </div>
            </div>
            <div className="flex items-center space-x-2">
              <Checkbox
                id="is_default"
                checked={formData.is_default}
                onCheckedChange={(checked) =>
                  setFormData({ ...formData, is_default: checked === true })
                }
              />
              <Label htmlFor="is_default">Default role for new users</Label>
            </div>
            <div className="space-y-2">
              <Label>Permissions</Label>
              <PermissionMatrix
                permissions={formData.permissions}
                onChange={(permissions) => setFormData({ ...formData, permissions })}
              />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setDialogOpen(false)}>
              Cancel
            </Button>
            <Button onClick={handleSave} disabled={saving || !formData.name}>
              {saving && <Loader2 className="h-4 w-4 mr-2 animate-spin" />}
              {editingRole ? "Save Changes" : "Create Role"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function GroupsTab() {
  const [groups, setGroups] = useState<GroupSummary[]>([]);
  const [roles, setRoles] = useState<Role[]>([]);
  const [loading, setLoading] = useState(true);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [editingGroup, setEditingGroup] = useState<GroupSummary | null>(null);
  const [formData, setFormData] = useState({
    name: "",
    description: "",
    role_id: "" as string | null,
    permissions: [] as Permission[],
  });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [groupsRes, rolesRes] = await Promise.all([listGroups(), listRoles()]);
      if (groupsRes.data) setGroups(groupsRes.data.groups);
      if (rolesRes.data) setRoles(rolesRes.data.roles);
    } catch {
      setError("Failed to load groups");
    }
    setLoading(false);
  }, []);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const openCreateDialog = () => {
    setEditingGroup(null);
    setFormData({ name: "", description: "", role_id: "", permissions: [] });
    setDialogOpen(true);
    setError(null);
  };

  const openEditDialog = (group: GroupSummary) => {
    setEditingGroup(group);
    setFormData({
      name: group.name,
      description: group.description || "",
      role_id: group.role_id || "",
      permissions: [],
    });
    setDialogOpen(true);
    setError(null);
  };

  const handleSave = async () => {
    setSaving(true);
    setError(null);
    try {
      if (editingGroup) {
        await updateGroup(editingGroup.id, {
          name: formData.name,
          description: formData.description || undefined,
          role_id: formData.role_id || null,
          permissions: formData.permissions,
        });
      } else {
        await createGroup({
          name: formData.name,
          description: formData.description || undefined,
          role_id: formData.role_id || null,
          permissions: formData.permissions,
        });
      }
      setDialogOpen(false);
      loadData();
    } catch {
      setError("Failed to save group");
    }
    setSaving(false);
  };

  const handleDelete = async (groupId: string) => {
    if (!confirm("Are you sure you want to delete this group?")) return;
    try {
      await deleteGroup(groupId);
      loadData();
    } catch {
      setError("Failed to delete group");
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
        <h3 className="text-lg font-medium">Groups ({groups.length})</h3>
        <Button onClick={openCreateDialog} size="sm">
          <Plus className="h-4 w-4 mr-2" />
          Add Group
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
              <TableHead>Role</TableHead>
              <TableHead>Description</TableHead>
              <TableHead>Created</TableHead>
              <TableHead className="w-[50px]"></TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {groups.map((group) => (
              <TableRow key={group.id}>
                <TableCell className="font-medium">{group.name}</TableCell>
                <TableCell>
                  {group.role_name ? (
                    <Badge variant="secondary">{group.role_name}</Badge>
                  ) : (
                    <span className="text-muted-foreground">Custom permissions</span>
                  )}
                </TableCell>
                <TableCell className="text-muted-foreground">
                  {group.description || "-"}
                </TableCell>
                <TableCell className="text-muted-foreground">
                  {new Date(group.created_at).toLocaleDateString()}
                </TableCell>
                <TableCell>
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                      <Button variant="ghost" size="icon">
                        <MoreHorizontal className="h-4 w-4" />
                      </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end">
                      <DropdownMenuItem onClick={() => openEditDialog(group)}>
                        <Pencil className="h-4 w-4 mr-2" />
                        Edit
                      </DropdownMenuItem>
                      <DropdownMenuItem
                        onClick={() => handleDelete(group.id)}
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
            {groups.length === 0 && (
              <TableRow>
                <TableCell colSpan={5} className="text-center py-8 text-muted-foreground">
                  No groups found
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </div>

      <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
        <DialogContent className="max-w-3xl max-h-[90vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>{editingGroup ? "Edit Group" : "Add Group"}</DialogTitle>
            <DialogDescription>
              {editingGroup
                ? "Update group details, role assignment, and permission overrides"
                : "Create a new group. Assign a role for base permissions, or use custom permissions only."}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-4 py-4">
            <div className="grid grid-cols-2 gap-4">
              <div className="space-y-2">
                <Label htmlFor="name">Name</Label>
                <Input
                  id="name"
                  value={formData.name}
                  onChange={(e) => setFormData({ ...formData, name: e.target.value })}
                  placeholder="Analytics Team"
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="description">Description</Label>
                <Input
                  id="description"
                  value={formData.description}
                  onChange={(e) => setFormData({ ...formData, description: e.target.value })}
                  placeholder="Team members working on analytics"
                />
              </div>
            </div>

            <div className="space-y-2">
              <Label htmlFor="role">Role Assignment</Label>
              <p className="text-sm text-muted-foreground">
                Members inherit permissions from the assigned role. Select "Custom permissions only" to define permissions manually.
              </p>
              <Select
                value={formData.role_id || "_none"}
                onValueChange={(value) => setFormData({ ...formData, role_id: value === "_none" ? "" : value })}
              >
                <SelectTrigger>
                  <SelectValue placeholder="Select a role" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="_none">Custom permissions only</SelectItem>
                  {roles.map((role) => (
                    <SelectItem key={role.id} value={role.id}>
                      {role.name}
                      {role.is_default && " (Default)"}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            <div className="space-y-2">
              <Label>Permission Overrides</Label>
              <p className="text-sm text-muted-foreground">
                {formData.role_id
                  ? "Add permissions beyond the assigned role. These override permissions stack with the role."
                  : "Define custom permissions for this group."}
              </p>
              <PermissionMatrix
                permissions={formData.permissions}
                onChange={(permissions) => setFormData({ ...formData, permissions })}
              />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setDialogOpen(false)}>
              Cancel
            </Button>
            <Button onClick={handleSave} disabled={saving || !formData.name}>
              {saving && <Loader2 className="h-4 w-4 mr-2 animate-spin" />}
              {editingGroup ? "Save Changes" : "Create Group"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function ServiceAccountsTab() {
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

  const copyToClipboard = () => {
    if (newApiKey) {
      navigator.clipboard.writeText(newApiKey);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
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
                      <Button variant="ghost" size="icon">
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
                <Button variant="outline" size="icon" onClick={copyToClipboard}>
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

export default function UserManagementPage() {
  const router = useRouter();
  const { user, isLoading, authEnabled } = useAuth();

  // Redirect to login if auth is enabled and user is not logged in
  useEffect(() => {
    if (!isLoading && authEnabled && !user) {
      router.push("/login");
    }
  }, [isLoading, authEnabled, user, router]);

  if (isLoading) {
    return (
      <div className="h-screen flex items-center justify-center bg-background">
        <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
      </div>
    );
  }

  return (
    <div className="h-screen flex flex-col bg-background">
      {/* Auth Disabled Banner */}
      {!authEnabled && (
        <Alert className="rounded-none border-x-0 border-t-0 bg-yellow-500/10 border-yellow-500/50">
          <ShieldAlert className="h-4 w-4 text-yellow-600" />
          <AlertDescription className="text-yellow-700 dark:text-yellow-400">
            Authentication is disabled. User management is not active.
          </AlertDescription>
        </Alert>
      )}

      {/* Header */}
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

      {/* Main Content */}
      <main className="flex-1 overflow-auto p-6">
        <div className="max-w-6xl mx-auto">
          {/* Back link */}
          <Link
            href="/"
            className="inline-flex items-center gap-2 text-sm text-muted-foreground hover:text-foreground mb-6"
          >
            <ArrowLeft className="h-4 w-4" />
            Back to Dashboard
          </Link>

          <div className="flex items-center gap-3 mb-6">
            <Users className="h-8 w-8 text-primary" />
            <div>
              <h1 className="text-2xl font-bold">User Management</h1>
              <p className="text-muted-foreground">
                Manage users, roles, groups, and service accounts
              </p>
            </div>
          </div>

          {!authEnabled ? (
            <Card>
              <CardContent className="py-12">
                <div className="text-center space-y-4">
                  <ShieldAlert className="h-16 w-16 mx-auto text-yellow-500" />
                  <h2 className="text-xl font-semibold">Authentication Disabled</h2>
                  <p className="text-muted-foreground max-w-md mx-auto">
                    User management is only available when authentication is enabled.
                    Set <code className="bg-muted px-1 py-0.5 rounded">FEATURE_AUTH_ENABLED=true</code> to enable authentication.
                  </p>
                </div>
              </CardContent>
            </Card>
          ) : (
            <RequireSuperAdmin
              fallback={
                <Card>
                  <CardContent className="py-12">
                    <div className="text-center space-y-4">
                      <Shield className="h-16 w-16 mx-auto text-muted-foreground" />
                      <h2 className="text-xl font-semibold">Access Denied</h2>
                      <p className="text-muted-foreground max-w-md mx-auto">
                        You need super admin privileges to access user management.
                      </p>
                    </div>
                  </CardContent>
                </Card>
              }
            >
              <Tabs defaultValue="users" className="space-y-4">
                <TabsList className="grid w-full grid-cols-4">
                  <TabsTrigger value="users" className="flex items-center gap-2">
                    <UserPlus className="h-4 w-4" />
                    Users
                  </TabsTrigger>
                  <TabsTrigger value="roles" className="flex items-center gap-2">
                    <Shield className="h-4 w-4" />
                    Roles
                  </TabsTrigger>
                  <TabsTrigger value="groups" className="flex items-center gap-2">
                    <Users className="h-4 w-4" />
                    Groups
                  </TabsTrigger>
                  <TabsTrigger value="service-accounts" className="flex items-center gap-2">
                    <Key className="h-4 w-4" />
                    Service Accounts
                  </TabsTrigger>
                </TabsList>

                <Card>
                  <CardContent className="pt-6">
                    <TabsContent value="users" className="mt-0">
                      <UsersTab />
                    </TabsContent>
                    <TabsContent value="roles" className="mt-0">
                      <RolesTab />
                    </TabsContent>
                    <TabsContent value="groups" className="mt-0">
                      <GroupsTab />
                    </TabsContent>
                    <TabsContent value="service-accounts" className="mt-0">
                      <ServiceAccountsTab />
                    </TabsContent>
                  </CardContent>
                </Card>
              </Tabs>
            </RequireSuperAdmin>
          )}
        </div>
      </main>
    </div>
  );
}
