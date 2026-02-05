"use client";

import { useEffect, useState } from "react";
import {
  listFeatureFlags,
  createFeatureFlag,
  updateFeatureFlag,
  toggleFeatureFlag,
  deleteFeatureFlag,
} from "@/lib/api";
import type { FeatureFlag, FeatureFlagCreate, FeatureFlagUpdate } from "@/types/config";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Switch } from "@/components/ui/switch";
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
import { Badge } from "@/components/ui/badge";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  AlertCircle,
  Edit,
  Flag,
  Loader2,
  MoreHorizontal,
  Plus,
  Trash2,
} from "lucide-react";

export function FeatureFlags() {
  const [flags, setFlags] = useState<FeatureFlag[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Dialog states
  const [createDialogOpen, setCreateDialogOpen] = useState(false);
  const [editDialogOpen, setEditDialogOpen] = useState(false);
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);
  const [selectedFlag, setSelectedFlag] = useState<FeatureFlag | null>(null);

  // Form states
  const [formKey, setFormKey] = useState("");
  const [formEnabled, setFormEnabled] = useState(false);
  const [formDescription, setFormDescription] = useState("");
  const [formMetadata, setFormMetadata] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const fetchFlags = async () => {
    setLoading(true);
    setError(null);
    const result = await listFeatureFlags();
    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      setFlags(result.data.flags);
    }
    setLoading(false);
  };

  useEffect(() => {
    fetchFlags();
  }, []);

  const handleCreate = async () => {
    setSubmitting(true);
    let metadata: Record<string, unknown> | undefined;
    if (formMetadata.trim()) {
      try {
        metadata = JSON.parse(formMetadata);
      } catch {
        setError("Invalid JSON in metadata field");
        setSubmitting(false);
        return;
      }
    }

    const flag: FeatureFlagCreate = {
      flag_key: formKey,
      enabled: formEnabled,
      description: formDescription || undefined,
      metadata,
    };

    const result = await createFeatureFlag(flag);
    if (result.error) {
      setError(result.error);
    } else {
      setCreateDialogOpen(false);
      resetForm();
      fetchFlags();
    }
    setSubmitting(false);
  };

  const handleUpdate = async () => {
    if (!selectedFlag) return;
    setSubmitting(true);

    let metadata: Record<string, unknown> | undefined;
    if (formMetadata.trim()) {
      try {
        metadata = JSON.parse(formMetadata);
      } catch {
        setError("Invalid JSON in metadata field");
        setSubmitting(false);
        return;
      }
    }

    const update: FeatureFlagUpdate = {
      enabled: formEnabled,
      description: formDescription || undefined,
      metadata,
    };

    const result = await updateFeatureFlag(selectedFlag.flag_key, update);
    if (result.error) {
      setError(result.error);
    } else {
      setEditDialogOpen(false);
      resetForm();
      fetchFlags();
    }
    setSubmitting(false);
  };

  const handleToggle = async (flag: FeatureFlag) => {
    const result = await toggleFeatureFlag(flag.flag_key);
    if (result.error) {
      setError(result.error);
    } else {
      fetchFlags();
    }
  };

  const handleDelete = async () => {
    if (!selectedFlag) return;
    setSubmitting(true);

    const result = await deleteFeatureFlag(selectedFlag.flag_key);
    if (result.error) {
      setError(result.error);
    } else {
      setDeleteDialogOpen(false);
      setSelectedFlag(null);
      fetchFlags();
    }
    setSubmitting(false);
  };

  const resetForm = () => {
    setFormKey("");
    setFormEnabled(false);
    setFormDescription("");
    setFormMetadata("");
    setSelectedFlag(null);
  };

  const openEditDialog = (flag: FeatureFlag) => {
    setSelectedFlag(flag);
    setFormEnabled(flag.enabled);
    setFormDescription(flag.description || "");
    setFormMetadata(flag.metadata ? JSON.stringify(flag.metadata, null, 2) : "");
    setEditDialogOpen(true);
  };

  const openDeleteDialog = (flag: FeatureFlag) => {
    setSelectedFlag(flag);
    setDeleteDialogOpen(true);
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Flag className="h-5 w-5" />
          <h3 className="text-lg font-medium">Feature Flags</h3>
        </div>
        <Button
          size="sm"
          onClick={() => {
            resetForm();
            setCreateDialogOpen(true);
          }}
        >
          <Plus className="mr-2 h-4 w-4" />
          Add Flag
        </Button>
      </div>

      {error && (
        <Alert variant="destructive">
          <AlertCircle className="h-4 w-4" />
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      {loading ? (
        <div className="flex items-center justify-center py-8">
          <Loader2 className="h-6 w-6 animate-spin" />
        </div>
      ) : flags.length === 0 ? (
        <div className="text-center py-8 text-muted-foreground">
          No feature flags configured yet.
        </div>
      ) : (
        <div className="overflow-x-auto border rounded-lg">
          <Table className="min-w-[600px]">
            <TableHeader>
              <TableRow>
                <TableHead>Flag Key</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Description</TableHead>
                <TableHead>Metadata</TableHead>
                <TableHead>Updated</TableHead>
                <TableHead className="w-12"></TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {flags.map((flag) => (
                <TableRow key={flag.id}>
                  <TableCell className="font-mono text-sm">{flag.flag_key}</TableCell>
                  <TableCell>
                    <div className="flex items-center gap-2">
                      <Switch
                        checked={flag.enabled}
                        onCheckedChange={() => handleToggle(flag)}
                      />
                      <Badge variant={flag.enabled ? "default" : "secondary"}>
                        {flag.enabled ? "Enabled" : "Disabled"}
                      </Badge>
                    </div>
                  </TableCell>
                  <TableCell className="max-w-xs truncate">
                    {flag.description || "-"}
                  </TableCell>
                  <TableCell className="font-mono text-xs max-w-xs truncate">
                    {flag.metadata ? JSON.stringify(flag.metadata) : "-"}
                  </TableCell>
                  <TableCell className="text-sm text-muted-foreground">
                    {new Date(flag.updated_at).toLocaleString()}
                  </TableCell>
                  <TableCell>
                    <DropdownMenu>
                      <DropdownMenuTrigger asChild>
                        <Button variant="ghost" size="sm">
                          <MoreHorizontal className="h-4 w-4" />
                        </Button>
                      </DropdownMenuTrigger>
                      <DropdownMenuContent align="end">
                        <DropdownMenuItem onClick={() => openEditDialog(flag)}>
                          <Edit className="mr-2 h-4 w-4" />
                          Edit
                        </DropdownMenuItem>
                        <DropdownMenuItem
                          className="text-destructive"
                          onClick={() => openDeleteDialog(flag)}
                        >
                          <Trash2 className="mr-2 h-4 w-4" />
                          Delete
                        </DropdownMenuItem>
                      </DropdownMenuContent>
                    </DropdownMenu>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}

      {/* Create Dialog */}
      <Dialog open={createDialogOpen} onOpenChange={setCreateDialogOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Create Feature Flag</DialogTitle>
            <DialogDescription>
              Add a new feature flag to control functionality.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-4">
            <div className="space-y-2">
              <Label htmlFor="flag-key">Flag Key</Label>
              <Input
                id="flag-key"
                placeholder="e.g., dark_mode, experimental_features"
                value={formKey}
                onChange={(e) => setFormKey(e.target.value)}
              />
            </div>
            <div className="flex items-center space-x-2">
              <Switch
                id="flag-enabled"
                checked={formEnabled}
                onCheckedChange={setFormEnabled}
              />
              <Label htmlFor="flag-enabled">Enabled by default</Label>
            </div>
            <div className="space-y-2">
              <Label htmlFor="flag-description">Description</Label>
              <Input
                id="flag-description"
                placeholder="What does this flag control?"
                value={formDescription}
                onChange={(e) => setFormDescription(e.target.value)}
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="flag-metadata">Metadata (JSON)</Label>
              <Textarea
                id="flag-metadata"
                placeholder='{"rollout_percentage": 50}'
                value={formMetadata}
                onChange={(e) => setFormMetadata(e.target.value)}
                rows={3}
              />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setCreateDialogOpen(false)}>
              Cancel
            </Button>
            <Button onClick={handleCreate} disabled={submitting || !formKey}>
              {submitting && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              Create
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Edit Dialog */}
      <Dialog open={editDialogOpen} onOpenChange={setEditDialogOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Edit Feature Flag</DialogTitle>
            <DialogDescription>
              Update the {selectedFlag?.flag_key} feature flag.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-4">
            <div className="flex items-center space-x-2">
              <Switch
                id="edit-flag-enabled"
                checked={formEnabled}
                onCheckedChange={setFormEnabled}
              />
              <Label htmlFor="edit-flag-enabled">Enabled</Label>
            </div>
            <div className="space-y-2">
              <Label htmlFor="edit-flag-description">Description</Label>
              <Input
                id="edit-flag-description"
                placeholder="What does this flag control?"
                value={formDescription}
                onChange={(e) => setFormDescription(e.target.value)}
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="edit-flag-metadata">Metadata (JSON)</Label>
              <Textarea
                id="edit-flag-metadata"
                placeholder='{"rollout_percentage": 50}'
                value={formMetadata}
                onChange={(e) => setFormMetadata(e.target.value)}
                rows={3}
              />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setEditDialogOpen(false)}>
              Cancel
            </Button>
            <Button onClick={handleUpdate} disabled={submitting}>
              {submitting && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              Update
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Delete Confirmation Dialog */}
      <Dialog open={deleteDialogOpen} onOpenChange={setDeleteDialogOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Delete Feature Flag</DialogTitle>
            <DialogDescription>
              Are you sure you want to delete {selectedFlag?.flag_key}? This action
              cannot be undone.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setDeleteDialogOpen(false)}>
              Cancel
            </Button>
            <Button variant="destructive" onClick={handleDelete} disabled={submitting}>
              {submitting && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              Delete
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
