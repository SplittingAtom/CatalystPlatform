"use client";

import { useEffect, useState } from "react";
import {
  listConfigs,
  createConfig,
  updateConfig,
  deleteConfig,
  reloadConfig,
} from "@/lib/api";
import type { ConfigItem, ConfigCreate, ConfigUpdate } from "@/types/config";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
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
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  AlertCircle,
  Edit,
  History,
  Loader2,
  MoreHorizontal,
  Plus,
  RefreshCw,
  Trash2,
} from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";

interface ConfigListProps {
  onViewHistory?: (key: string) => void;
}

export function ConfigList({ onViewHistory }: ConfigListProps) {
  const [configs, setConfigs] = useState<ConfigItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [environment, setEnvironment] = useState("production");

  // Dialog states
  const [createDialogOpen, setCreateDialogOpen] = useState(false);
  const [editDialogOpen, setEditDialogOpen] = useState(false);
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);
  const [selectedConfig, setSelectedConfig] = useState<ConfigItem | null>(null);

  // Form states
  const [formKey, setFormKey] = useState("");
  const [formValue, setFormValue] = useState("");
  const [formDescription, setFormDescription] = useState("");
  const [formIsSecret, setFormIsSecret] = useState(false);
  const [formChangeReason, setFormChangeReason] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const fetchConfigs = async () => {
    setLoading(true);
    setError(null);
    const result = await listConfigs(environment);
    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      setConfigs(result.data.configs);
    }
    setLoading(false);
  };

  useEffect(() => {
    fetchConfigs();
  }, [environment]);

  const handleCreate = async () => {
    setSubmitting(true);
    let parsedValue: unknown;
    try {
      parsedValue = JSON.parse(formValue);
    } catch {
      parsedValue = formValue;
    }

    const config: ConfigCreate = {
      config_key: formKey,
      config_value: parsedValue,
      environment,
      description: formDescription || undefined,
      is_secret: formIsSecret,
    };

    const result = await createConfig(config);
    if (result.error) {
      setError(result.error);
    } else {
      setCreateDialogOpen(false);
      resetForm();
      fetchConfigs();
    }
    setSubmitting(false);
  };

  const handleUpdate = async () => {
    if (!selectedConfig) return;
    setSubmitting(true);

    let parsedValue: unknown;
    try {
      parsedValue = JSON.parse(formValue);
    } catch {
      parsedValue = formValue;
    }

    const update: ConfigUpdate = {
      config_value: parsedValue,
      description: formDescription || undefined,
      change_reason: formChangeReason || undefined,
    };

    const result = await updateConfig(selectedConfig.config_key, update, environment);
    if (result.error) {
      setError(result.error);
    } else {
      setEditDialogOpen(false);
      resetForm();
      fetchConfigs();
    }
    setSubmitting(false);
  };

  const handleDelete = async () => {
    if (!selectedConfig) return;
    setSubmitting(true);

    const result = await deleteConfig(selectedConfig.config_key, environment);
    if (result.error) {
      setError(result.error);
    } else {
      setDeleteDialogOpen(false);
      setSelectedConfig(null);
      fetchConfigs();
    }
    setSubmitting(false);
  };

  const handleReload = async () => {
    setLoading(true);
    await reloadConfig();
    fetchConfigs();
  };

  const resetForm = () => {
    setFormKey("");
    setFormValue("");
    setFormDescription("");
    setFormIsSecret(false);
    setFormChangeReason("");
    setSelectedConfig(null);
  };

  const openEditDialog = (config: ConfigItem) => {
    setSelectedConfig(config);
    setFormValue(
      typeof config.config_value === "string"
        ? config.config_value
        : JSON.stringify(config.config_value, null, 2)
    );
    setFormDescription(config.description || "");
    setFormIsSecret(config.is_secret);
    setFormChangeReason("");
    setEditDialogOpen(true);
  };

  const openDeleteDialog = (config: ConfigItem) => {
    setSelectedConfig(config);
    setDeleteDialogOpen(true);
  };

  const formatValue = (value: unknown, isSecret: boolean): string => {
    if (isSecret) return "********";
    if (typeof value === "string") return value;
    return JSON.stringify(value);
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-4">
          <Label>Environment</Label>
          <Select value={environment} onValueChange={setEnvironment}>
            <SelectTrigger className="w-40">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="production">Production</SelectItem>
              <SelectItem value="staging">Staging</SelectItem>
              <SelectItem value="development">Development</SelectItem>
            </SelectContent>
          </Select>
        </div>
        <div className="flex gap-2">
          <Button variant="outline" size="sm" onClick={handleReload}>
            <RefreshCw className="mr-2 h-4 w-4" />
            Reload Cache
          </Button>
          <Button
            size="sm"
            onClick={() => {
              resetForm();
              setCreateDialogOpen(true);
            }}
          >
            <Plus className="mr-2 h-4 w-4" />
            Add Config
          </Button>
        </div>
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
      ) : configs.length === 0 ? (
        <div className="text-center py-8 text-muted-foreground">
          No configurations found for {environment} environment.
        </div>
      ) : (
        <div className="overflow-x-auto border rounded-lg">
          <Table className="min-w-[600px]">
            <TableHeader>
              <TableRow>
                <TableHead>Key</TableHead>
                <TableHead>Value</TableHead>
                <TableHead>Version</TableHead>
                <TableHead>Description</TableHead>
                <TableHead>Updated</TableHead>
                <TableHead className="w-12"></TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {configs.map((config) => (
                <TableRow key={config.id}>
                  <TableCell className="font-mono text-sm">
                    {config.config_key}
                    {config.is_secret && (
                      <span className="ml-2 text-xs text-muted-foreground">(secret)</span>
                    )}
                  </TableCell>
                  <TableCell className="font-mono text-sm max-w-xs truncate">
                    {formatValue(config.config_value, config.is_secret)}
                  </TableCell>
                  <TableCell>v{config.version}</TableCell>
                  <TableCell className="max-w-xs truncate">
                    {config.description || "-"}
                  </TableCell>
                  <TableCell className="text-sm text-muted-foreground">
                    {new Date(config.updated_at).toLocaleString()}
                  </TableCell>
                  <TableCell>
                    <DropdownMenu>
                      <DropdownMenuTrigger asChild>
                        <Button variant="ghost" size="sm">
                          <MoreHorizontal className="h-4 w-4" />
                        </Button>
                      </DropdownMenuTrigger>
                      <DropdownMenuContent align="end">
                        <DropdownMenuItem onClick={() => openEditDialog(config)}>
                          <Edit className="mr-2 h-4 w-4" />
                          Edit
                        </DropdownMenuItem>
                        {onViewHistory && (
                          <DropdownMenuItem
                            onClick={() => onViewHistory(config.config_key)}
                          >
                            <History className="mr-2 h-4 w-4" />
                            View History
                          </DropdownMenuItem>
                        )}
                        <DropdownMenuItem
                          className="text-destructive"
                          onClick={() => openDeleteDialog(config)}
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
            <DialogTitle>Add Configuration</DialogTitle>
            <DialogDescription>
              Create a new configuration for the {environment} environment.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-4">
            <div className="space-y-2">
              <Label htmlFor="key">Key</Label>
              <Input
                id="key"
                placeholder="e.g., s3.endpoint"
                value={formKey}
                onChange={(e) => setFormKey(e.target.value)}
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="value">Value</Label>
              <Textarea
                id="value"
                placeholder="Configuration value (JSON or string)"
                value={formValue}
                onChange={(e) => setFormValue(e.target.value)}
                rows={3}
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="description">Description</Label>
              <Input
                id="description"
                placeholder="Optional description"
                value={formDescription}
                onChange={(e) => setFormDescription(e.target.value)}
              />
            </div>
            <div className="flex items-center space-x-2">
              <Checkbox
                id="is_secret"
                checked={formIsSecret}
                onCheckedChange={(checked) => setFormIsSecret(checked === true)}
              />
              <Label htmlFor="is_secret">Mark as secret (value will be masked)</Label>
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setCreateDialogOpen(false)}>
              Cancel
            </Button>
            <Button onClick={handleCreate} disabled={submitting || !formKey || !formValue}>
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
            <DialogTitle>Edit Configuration</DialogTitle>
            <DialogDescription>
              Update {selectedConfig?.config_key} in {environment} environment.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-4">
            <div className="space-y-2">
              <Label htmlFor="edit-value">Value</Label>
              <Textarea
                id="edit-value"
                placeholder="Configuration value (JSON or string)"
                value={formValue}
                onChange={(e) => setFormValue(e.target.value)}
                rows={3}
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="edit-description">Description</Label>
              <Input
                id="edit-description"
                placeholder="Optional description"
                value={formDescription}
                onChange={(e) => setFormDescription(e.target.value)}
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="change-reason">Change Reason</Label>
              <Input
                id="change-reason"
                placeholder="Why are you making this change?"
                value={formChangeReason}
                onChange={(e) => setFormChangeReason(e.target.value)}
              />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setEditDialogOpen(false)}>
              Cancel
            </Button>
            <Button onClick={handleUpdate} disabled={submitting || !formValue}>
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
            <DialogTitle>Delete Configuration</DialogTitle>
            <DialogDescription>
              Are you sure you want to delete {selectedConfig?.config_key}? This action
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
