"use client";

import { useState, useEffect, useCallback, useRef } from "react";
import { Loader2, MoreHorizontal, Pencil, Plus, Trash2, UserCheck, Users, X } from "lucide-react";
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
  listGroups,
  getGroup,
  createGroup,
  updateGroup,
  deleteGroup,
  listRoles,
  listUsers,
} from "@/lib/api";
import { takeOverMembership } from "@/lib/api/sso";
import { adminErrorMessage } from "@/lib/sso";
import type { GroupSummary, Role, Permission, UserSummary } from "@/types/auth";
import { PermissionMatrix } from "./permission-matrix";

export function GroupsTab() {
  const [groups, setGroups] = useState<GroupSummary[]>([]);
  const [roles, setRoles] = useState<Role[]>([]);
  const [users, setUsers] = useState<UserSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [editingGroup, setEditingGroup] = useState<GroupSummary | null>(null);
  const [formData, setFormData] = useState({
    name: "",
    description: "",
    role_id: "" as string | null,
    permissions: [] as Permission[],
    user_ids: [] as string[],
  });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loadingMembers, setLoadingMembers] = useState(false);
  // Saving replaces the group's members and permissions, so an existing group
  // may only be saved once both were read.
  const [detailsLoaded, setDetailsLoaded] = useState(false);
  const openedGroup = useRef<string | null>(null);
  const [membersOnly, setMembersOnly] = useState(false);
  // user id -> provider display name, for memberships managed by Entra
  const [managedMembers, setManagedMembers] = useState<Record<string, string>>({});

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [groupsRes, rolesRes, usersRes] = await Promise.all([
        listGroups(),
        listRoles(),
        listUsers(),
      ]);
      if (groupsRes.data) setGroups(groupsRes.data.groups);
      if (rolesRes.data) setRoles(rolesRes.data.roles);
      if (usersRes.data) setUsers(usersRes.data.users);
    } catch {
      setError("Failed to load groups");
    }
    setLoading(false);
  }, []);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const openCreateDialog = () => {
    openedGroup.current = null;
    setLoadingMembers(false);
    setManagedMembers({});
    setEditingGroup(null);
    setMembersOnly(false);
    setFormData({ name: "", description: "", role_id: "", permissions: [], user_ids: [] });
    setDialogOpen(true);
    setError(null);
  };

  const openEditDialog = async (group: GroupSummary, onlyMembers = false) => {
    openedGroup.current = group.id;
    setDetailsLoaded(false);
    setEditingGroup(group);
    setMembersOnly(onlyMembers);
    setManagedMembers({});
    setFormData({
      name: group.name,
      description: group.description || "",
      role_id: group.role_id || "",
      permissions: [],
      user_ids: [],
    });
    setDialogOpen(true);
    setError(null);

    // Fetch full group details to get members and permissions
    setLoadingMembers(true);
    const res = await getGroup(group.id);
    if (openedGroup.current !== group.id) return; // another group was opened meanwhile
    setLoadingMembers(false);
    if (!res.data) {
      setError(`Could not load this group, so it cannot be saved: ${adminErrorMessage(res.error)}`);
      return;
    }
    const groupData = res.data;
    setManagedMembers(
      Object.fromEntries(
        groupData.members
          .filter((m: UserSummary) => m.managed_by_provider)
          .map((m: UserSummary) => [m.id, m.managed_by_provider as string]),
      ),
    );
    setFormData((prev) => ({
      ...prev,
      role_id: groupData.role_id || "",
      permissions: groupData.permissions || [],
      user_ids: groupData.members.map((m: UserSummary) => m.id),
    }));
    setDetailsLoaded(true);
  };

  const handleSave = async () => {
    setSaving(true);
    setError(null);
    const details = {
      name: formData.name,
      role_id: formData.role_id || null,
      permissions: formData.permissions,
      user_ids: formData.user_ids,
    };
    const res = !editingGroup
      ? await createGroup({ ...details, description: formData.description || undefined })
      : membersOnly
        ? await updateGroup(editingGroup.id, { user_ids: formData.user_ids })
        : await updateGroup(editingGroup.id, { ...details, description: formData.description });
    setSaving(false);
    if (res.error) {
      setError(adminErrorMessage(res.error));
      return;
    }
    setDialogOpen(false);
    loadData();
  };

  const handleTakeOver = async (userId: string) => {
    if (!editingGroup) return;
    if (
      !confirm(
        "Take over this membership? Entra will no longer add or remove this user in this group; it becomes a manual membership.",
      )
    )
      return;
    const res = await takeOverMembership(userId, editingGroup.id);
    if (res.error) {
      setError(adminErrorMessage(res.error));
      return;
    }
    setManagedMembers((prev) =>
      Object.fromEntries(Object.entries(prev).filter(([id]) => id !== userId)),
    );
  };

  const handleDelete = async (groupId: string) => {
    if (!confirm("Are you sure you want to delete this group?")) return;
    const res = await deleteGroup(groupId);
    if (res.error) {
      setError(adminErrorMessage(res.error));
      return;
    }
    loadData();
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

      {error && !dialogOpen && (
        <Alert variant="destructive">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      <div className="border rounded-lg">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Name</TableHead>
              <TableHead>Members</TableHead>
              <TableHead>Role</TableHead>
              <TableHead>Created</TableHead>
              <TableHead className="w-[50px]"></TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {groups.map((group) => (
              <TableRow
                key={group.id}
                className="cursor-pointer hover:bg-muted/50"
                onClick={() => openEditDialog(group)}
              >
                <TableCell className="py-2">
                  <button
                    type="button"
                    className="font-medium text-left hover:underline"
                    onClick={(e) => {
                      e.stopPropagation();
                      openEditDialog(group);
                    }}
                  >
                    {group.name}
                  </button>
                  {group.description && (
                    <div className="text-sm text-muted-foreground">{group.description}</div>
                  )}
                </TableCell>
                <TableCell className="py-2">
                  <Badge variant="secondary">{group.member_count}</Badge>
                </TableCell>
                <TableCell className="py-2">
                  {group.role_name ? (
                    <Badge variant="secondary">{group.role_name}</Badge>
                  ) : (
                    <span className="text-muted-foreground">Custom permissions</span>
                  )}
                </TableCell>
                <TableCell className="py-2 text-muted-foreground">
                  {new Date(group.created_at).toLocaleDateString()}
                </TableCell>
                <TableCell className="py-2" onClick={(e) => e.stopPropagation()}>
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                      <Button variant="ghost" size="icon" aria-label="Group actions">
                        <MoreHorizontal className="h-4 w-4" />
                      </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end">
                      <DropdownMenuItem onClick={() => openEditDialog(group, false)}>
                        <Pencil className="h-4 w-4 mr-2" />
                        Edit role and permissions
                      </DropdownMenuItem>
                      <DropdownMenuItem onClick={() => openEditDialog(group, true)}>
                        <Users className="h-4 w-4 mr-2" />
                        Manage members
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
            <DialogTitle>
              {membersOnly ? `Manage Members - ${editingGroup?.name}` : editingGroup ? "Edit Group" : "Add Group"}
            </DialogTitle>
            <DialogDescription>
              {membersOnly
                ? "Add or remove users from this group."
                : editingGroup
                ? "Update group details, role assignment, and permission overrides"
                : "Create a new group. Assign a role for base permissions, or use custom permissions only."}
            </DialogDescription>
          </DialogHeader>
          {error && (
            <Alert variant="destructive">
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}
          <div className="space-y-4 py-4">
            {!membersOnly && (
              <>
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
              </>
            )}

            <div className="space-y-2">
              {!membersOnly && (
                <>
                  <Label>Members</Label>
                  <p className="text-sm text-muted-foreground">
                    Add or remove users from this group.
                  </p>
                </>
              )}
              {loadingMembers ? (
                <div className="flex items-center justify-center py-4">
                  <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
                </div>
              ) : (
                <div className="space-y-2">
                  {/* Current members */}
                  <div className="border rounded-md p-3 space-y-2 max-h-[150px] overflow-y-auto">
                    {formData.user_ids.length === 0 ? (
                      <p className="text-sm text-muted-foreground">No members</p>
                    ) : (
                      formData.user_ids.map((userId) => {
                        const user = users.find((u) => u.id === userId);
                        return (
                          <div key={userId} className="flex items-center justify-between">
                            <span className="flex items-center gap-2 text-sm">
                              {user?.display_name || user?.email || userId}
                              {managedMembers[userId] && (
                                <Badge variant="outline" className="text-xs">
                                  Managed by {managedMembers[userId]}
                                </Badge>
                              )}
                            </span>
                            <div className="flex items-center gap-1">
                              {managedMembers[userId] && (
                                <Button
                                  variant="ghost"
                                  size="sm"
                                  className="h-6 px-2 text-xs"
                                  onClick={() => handleTakeOver(userId)}
                                >
                                  <UserCheck className="mr-1 h-3 w-3" />
                                  Take over
                                </Button>
                              )}
                              <Button
                                variant="ghost"
                                size="icon"
                                className="h-6 w-6"
                                disabled={!!managedMembers[userId]}
                                onClick={() => setFormData({
                                  ...formData,
                                  user_ids: formData.user_ids.filter((id) => id !== userId),
                                })}
                                aria-label="Remove user"
                              >
                                <X className="h-3 w-3" />
                              </Button>
                            </div>
                          </div>
                        );
                      })
                    )}
                  </div>
                  {/* Add member dropdown */}
                  <Select
                    value=""
                    onValueChange={(userId) => {
                      if (userId && !formData.user_ids.includes(userId)) {
                        setFormData({ ...formData, user_ids: [...formData.user_ids, userId] });
                      }
                    }}
                  >
                    <SelectTrigger>
                      <SelectValue placeholder="Add a member..." />
                    </SelectTrigger>
                    <SelectContent>
                      {users
                        .filter((u) => u.is_active && !formData.user_ids.includes(u.id))
                        .map((user) => (
                          <SelectItem key={user.id} value={user.id}>
                            {user.display_name || user.email}
                          </SelectItem>
                        ))}
                    </SelectContent>
                  </Select>
                </div>
              )}
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setDialogOpen(false)}>
              Cancel
            </Button>
            <Button onClick={handleSave} disabled={saving || (!!editingGroup && !detailsLoaded) || (!membersOnly && !formData.name)}>
              {saving && <Loader2 className="h-4 w-4 mr-2 animate-spin" />}
              {membersOnly ? "Save Members" : editingGroup ? "Save Changes" : "Create Group"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
