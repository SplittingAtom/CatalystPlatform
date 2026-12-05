"use client";

import { useState, useEffect, useCallback } from "react";
import { KeyRound, Loader2, MoreHorizontal, Pencil, Plus, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { PasswordInput } from "@/components/ui/password-input";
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
import { UserSsoSection } from "@/components/sso/user-sso-section";
import {
  listUsers,
  createUser,
  updateUser,
  deleteUser,
  listRoles,
  listGroups,
  adminSetUserPassword,
} from "@/lib/api";
import { PASSWORD_MIN_LENGTH, type UserSummary, type Role, type GroupSummary } from "@/types/auth";

export function UsersTab() {
  const [users, setUsers] = useState<UserSummary[]>([]);
  const [roles, setRoles] = useState<Role[]>([]);
  const [groups, setGroups] = useState<GroupSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [editingUser, setEditingUser] = useState<UserSummary | null>(null);
  const [formData, setFormData] = useState({
    email: "",
    display_name: "",
    role_id: "",
    is_super_admin: false,
    group_ids: [] as string[],
  });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Password reset dialog state
  const [passwordDialogOpen, setPasswordDialogOpen] = useState(false);
  const [passwordTarget, setPasswordTarget] = useState<UserSummary | null>(null);
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [passwordSaving, setPasswordSaving] = useState(false);
  const [passwordError, setPasswordError] = useState<string | null>(null);
  const [passwordSuccess, setPasswordSuccess] = useState<string | null>(null);

  const openPasswordDialog = (user: UserSummary) => {
    setPasswordTarget(user);
    setNewPassword("");
    setConfirmPassword("");
    setPasswordError(null);
    setPasswordSuccess(null);
    setPasswordDialogOpen(true);
  };

  const handleSetPassword = async () => {
    if (!passwordTarget) return;
    if (newPassword.length < PASSWORD_MIN_LENGTH) {
      setPasswordError(`Password must be at least ${PASSWORD_MIN_LENGTH} characters.`);
      return;
    }
    if (newPassword !== confirmPassword) {
      setPasswordError("Passwords do not match.");
      return;
    }
    setPasswordSaving(true);
    setPasswordError(null);
    const result = await adminSetUserPassword(passwordTarget.id, newPassword);
    setPasswordSaving(false);
    if (result.error) {
      setPasswordError(result.error);
      return;
    }
    setPasswordSuccess(`Password updated for ${passwordTarget.email}.`);
    setNewPassword("");
    setConfirmPassword("");
  };

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [usersRes, rolesRes, groupsRes] = await Promise.all([
        listUsers(),
        listRoles(),
        listGroups(),
      ]);
      if (usersRes.data) setUsers(usersRes.data.users);
      if (rolesRes.data) setRoles(rolesRes.data.roles);
      if (groupsRes.data) setGroups(groupsRes.data.groups);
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
    setFormData({ email: "", display_name: "", role_id: "", is_super_admin: false, group_ids: [] });
    setDialogOpen(true);
    setError(null);
  };

  const openEditDialog = (user: UserSummary) => {
    setEditingUser(user);
    const userRole = roles.find((r) => r.name === user.role_name);
    // Map group names back to group IDs
    const userGroupIds = groups
      .filter((g) => user.group_names.includes(g.name))
      .map((g) => g.id);
    setFormData({
      email: user.email,
      display_name: user.display_name || "",
      role_id: userRole?.id || "",
      is_super_admin: user.is_super_admin,
      group_ids: userGroupIds,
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
          group_ids: formData.group_ids,
        });
      } else {
        await createUser({
          email: formData.email,
          display_name: formData.display_name || undefined,
          role_id: formData.role_id || undefined,
          is_super_admin: formData.is_super_admin,
          group_ids: formData.group_ids,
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
    if (
      !confirm(
        "Permanently delete this user? This removes the Catalyst record and the linked Supabase identity. This cannot be undone.",
      )
    )
      return;
    try {
      await deleteUser(userId, { hard: true });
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
              <TableHead>Groups</TableHead>
              <TableHead>Status</TableHead>
              <TableHead className="w-[50px]"></TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {users.map((user) => (
              <TableRow key={user.id}>
                <TableCell className="font-medium">{user.email}</TableCell>
                <TableCell>
                  <div className="flex flex-wrap items-center gap-2">
                    {user.display_name || "-"}
                    {user.is_super_admin && (
                      <Badge variant="secondary" className="text-xs">
                        SA
                      </Badge>
                    )}
                    {(user.sso_providers ?? []).map((provider) => (
                      <span
                        key={`sso-${provider}`}
                        role="img"
                        aria-label={`${provider} SSO`}
                        title={`Signs in with ${provider} single sign-on`}
                        className="inline-flex shrink-0 text-sky-500 dark:text-sky-400"
                      >
                        <KeyRound className="h-3.5 w-3.5" aria-hidden="true" />
                      </span>
                    ))}
                    {(user.sso_link_pending ?? [])
                      .filter((provider) => !(user.sso_providers ?? []).includes(provider))
                      .map((provider) => (
                        <span
                          key={`sso-pending-${provider}`}
                          role="img"
                          aria-label={`${provider} SSO pending`}
                          title={`${provider} SSO pending: links at this user's next ${provider} sign-in`}
                          className="inline-flex shrink-0 text-muted-foreground"
                        >
                          <KeyRound className="h-3.5 w-3.5" aria-hidden="true" />
                        </span>
                      ))}
                    {user.is_idp_managed && (
                      <Badge variant="outline" className="text-xs" title="SSO-only account: no local password">
                        SSO only
                      </Badge>
                    )}
                    {user.setup_super_admin && (
                      <Badge variant="outline" className="text-xs">
                        Break-glass account
                      </Badge>
                    )}
                  </div>
                </TableCell>
                <TableCell>{user.role_name || "No role"}</TableCell>
                <TableCell>
                  <div className="flex flex-wrap gap-1">
                    {user.group_names.length > 0 ? (
                      user.group_names.map((name) => (
                        <Badge key={name} variant="outline">{name}</Badge>
                      ))
                    ) : (
                      <span className="text-muted-foreground">-</span>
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
                      <Button variant="ghost" size="icon" aria-label="User actions">
                        <MoreHorizontal className="h-4 w-4" />
                      </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end">
                      <DropdownMenuItem onClick={() => openEditDialog(user)}>
                        <Pencil className="h-4 w-4 mr-2" />
                        Edit
                      </DropdownMenuItem>
                      <DropdownMenuItem
                        onClick={() => openPasswordDialog(user)}
                        disabled={user.is_idp_managed}
                        title={user.is_idp_managed ? "SSO-only account: no local password" : undefined}
                      >
                        <KeyRound className="h-4 w-4 mr-2" />
                        Set Password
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
                <TableCell colSpan={6} className="text-center py-8 text-muted-foreground">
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
            <div className="space-y-2">
              <Label>Groups</Label>
              <div className="border rounded-md p-3 space-y-2 max-h-[150px] overflow-y-auto">
                {groups.length === 0 ? (
                  <p className="text-sm text-muted-foreground">No groups available</p>
                ) : (
                  groups.map((group) => (
                    <div key={group.id} className="flex items-center space-x-2">
                      <Checkbox
                        id={`group-${group.id}`}
                        checked={formData.group_ids.includes(group.id)}
                        onCheckedChange={(checked) => {
                          if (checked) {
                            setFormData({ ...formData, group_ids: [...formData.group_ids, group.id] });
                          } else {
                            setFormData({ ...formData, group_ids: formData.group_ids.filter((id) => id !== group.id) });
                          }
                        }}
                      />
                      <Label htmlFor={`group-${group.id}`} className="font-normal">
                        {group.name}
                      </Label>
                    </div>
                  ))
                )}
              </div>
            </div>
            {editingUser && <UserSsoSection userId={editingUser.id} />}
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

      <Dialog open={passwordDialogOpen} onOpenChange={setPasswordDialogOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Set Password</DialogTitle>
            <DialogDescription>
              {passwordTarget ? (
                <>
                  Reset the password for{" "}
                  <span className="font-mono">{passwordTarget.email}</span>.
                  The user will need to sign in again with the new password.
                </>
              ) : null}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-4 py-2">
            {passwordError && (
              <Alert variant="destructive">
                <AlertDescription>{passwordError}</AlertDescription>
              </Alert>
            )}
            {passwordSuccess && (
              <Alert>
                <AlertDescription>{passwordSuccess}</AlertDescription>
              </Alert>
            )}
            <div className="space-y-2">
              <Label htmlFor="admin-new-password">New password</Label>
              <PasswordInput
                id="admin-new-password"
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                placeholder={`Minimum ${PASSWORD_MIN_LENGTH} characters`}
                autoComplete="new-password"
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="admin-confirm-password">Confirm password</Label>
              <PasswordInput
                id="admin-confirm-password"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                autoComplete="new-password"
              />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setPasswordDialogOpen(false)}>
              Close
            </Button>
            <Button
              onClick={handleSetPassword}
              disabled={passwordSaving || !newPassword || !confirmPassword}
            >
              {passwordSaving && <Loader2 className="h-4 w-4 mr-2 animate-spin" />}
              Update Password
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
