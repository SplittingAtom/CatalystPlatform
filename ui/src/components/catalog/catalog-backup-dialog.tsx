"use client";

import { useState, useEffect } from "react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Checkbox } from "@/components/ui/checkbox";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  Download,
  Trash2,
  RotateCcw,
  Plus,
  Lock,
  AlertTriangle,
  CheckCircle,
  FileArchive,
  Loader2,
  Eye,
  EyeOff,
  RefreshCw,
} from "lucide-react";
import {
  createCatalogBackup,
  listCatalogBackups,
  downloadCatalogBackup,
  restoreCatalogBackup,
  deleteCatalogBackup,
  type CatalogBackupInfo,
  type RestoreResponse,
} from "@/lib/catalog-backup-api";

interface CatalogBackupDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export function CatalogBackupDialog({
  open,
  onOpenChange,
}: CatalogBackupDialogProps) {
  const [activeTab, setActiveTab] = useState<"list" | "create" | "restore">(
    "list"
  );
  const [backups, setBackups] = useState<CatalogBackupInfo[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);

  // Create backup form state
  const [createPassword, setCreatePassword] = useState("");
  const [createPasswordConfirm, setCreatePasswordConfirm] = useState("");
  const [showCreatePassword, setShowCreatePassword] = useState(false);

  // Restore form state
  const [restoreFilename, setRestoreFilename] = useState<string | null>(null);
  const [restorePassword, setRestorePassword] = useState("");
  const [showRestorePassword, setShowRestorePassword] = useState(false);
  const [restoreBuckets, setRestoreBuckets] = useState(true);
  const [restoreOverrides, setRestoreOverrides] = useState(true);
  const [restoreResult, setRestoreResult] = useState<RestoreResponse | null>(
    null
  );

  // Delete confirmation state
  const [deleteFilename, setDeleteFilename] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      loadBackups();
    } else {
      // Clear sensitive data when dialog closes
      setCreatePassword("");
      setCreatePasswordConfirm("");
      setShowCreatePassword(false);
      setRestorePassword("");
      setShowRestorePassword(false);
      setRestoreResult(null);
      setError(null);
      setSuccess(null);
    }
  }, [open]);

  async function loadBackups() {
    setLoading(true);
    setError(null);
    try {
      const result = await listCatalogBackups();
      if (result.error) {
        setError(result.error);
      } else if (result.data) {
        setBackups(result.data.backups);
      }
    } catch (e) {
      setError(String(e));
    }
    setLoading(false);
  }

  async function handleCreateBackup() {
    if (createPassword.length < 8) {
      setError("Password must be at least 8 characters");
      return;
    }
    if (createPassword !== createPasswordConfirm) {
      setError("Passwords do not match");
      return;
    }

    setLoading(true);
    setError(null);
    setSuccess(null);

    try {
      const result = await createCatalogBackup(createPassword);
      if (result.error) {
        setError(result.error);
      } else if (result.data) {
        setSuccess(
          `Backup created: ${result.data.filename} (${result.data.bucket_count} buckets, ${result.data.override_count} overrides)`
        );
        setCreatePassword("");
        setCreatePasswordConfirm("");
        setShowCreatePassword(false);
        setActiveTab("list");
        await loadBackups();
      }
    } catch (e) {
      setError(String(e));
    }
    setLoading(false);
  }

  async function handleDownload(filename: string) {
    try {
      await downloadCatalogBackup(filename);
    } catch (e) {
      setError(String(e));
    }
  }

  async function handleRestore() {
    if (!restoreFilename) {
      setError("No backup selected");
      return;
    }
    if (!restorePassword) {
      setError("Password is required");
      return;
    }

    setLoading(true);
    setError(null);
    setSuccess(null);
    setRestoreResult(null);

    try {
      const result = await restoreCatalogBackup({
        filename: restoreFilename,
        password: restorePassword,
        restore_buckets: restoreBuckets,
        restore_overrides: restoreOverrides,
      });
      if (result.error) {
        setError(result.error);
      } else if (result.data) {
        setRestoreResult(result.data);
        if (result.data.success) {
          setSuccess("Restore completed successfully");
          setRestorePassword("");
          setShowRestorePassword(false);
        } else {
          setError(result.data.message);
        }
      }
    } catch (e) {
      setError(String(e));
    }
    setLoading(false);
  }

  async function handleDelete(filename: string) {
    setLoading(true);
    setError(null);

    try {
      const result = await deleteCatalogBackup(filename);
      if (result.error) {
        setError(result.error);
      } else {
        setSuccess(`Deleted: ${filename}`);
        setDeleteFilename(null);
        await loadBackups();
      }
    } catch (e) {
      setError(String(e));
    }
    setLoading(false);
  }

  function formatDate(dateString: string) {
    return new Date(dateString).toLocaleString();
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl max-h-[80vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <FileArchive className="h-5 w-5" />
            Catalog Backup & Restore
          </DialogTitle>
          <DialogDescription>
            Create password-protected backups of storage bucket configurations
            and namespace overrides.
          </DialogDescription>
        </DialogHeader>

        {error && (
          <Alert variant="destructive">
            <AlertTriangle className="h-4 w-4" />
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}

        {success && (
          <Alert>
            <CheckCircle className="h-4 w-4" />
            <AlertDescription>{success}</AlertDescription>
          </Alert>
        )}

        <Tabs
          value={activeTab}
          onValueChange={(v) => setActiveTab(v as typeof activeTab)}
        >
          <TabsList className="grid w-full grid-cols-3">
            <TabsTrigger value="list">Backups</TabsTrigger>
            <TabsTrigger value="create">Create</TabsTrigger>
            <TabsTrigger value="restore">Restore</TabsTrigger>
          </TabsList>

          <TabsContent value="list" className="space-y-4">
            <div className="flex justify-between items-center">
              <h3 className="text-sm font-medium">Available Backups</h3>
              <Button variant="ghost" size="sm" onClick={loadBackups}>
                <RefreshCw
                  className={`h-4 w-4 ${loading ? "animate-spin" : ""}`}
                />
              </Button>
            </div>

            {loading && backups.length === 0 ? (
              <div className="text-center py-8 text-muted-foreground">
                <Loader2 className="h-6 w-6 animate-spin mx-auto mb-2" />
                Loading backups...
              </div>
            ) : backups.length === 0 ? (
              <div className="text-center py-8 text-muted-foreground">
                No backups found. Create one using the Create tab.
              </div>
            ) : (
              <div className="space-y-2">
                {backups.map((backup) => (
                  <div
                    key={backup.filename}
                    className="flex items-center justify-between p-3 border rounded-lg"
                  >
                    <div className="flex-1 min-w-0">
                      <div className="flex items-center gap-2">
                        <FileArchive className="h-4 w-4 text-muted-foreground flex-shrink-0" />
                        <span className="font-mono text-sm truncate">
                          {backup.filename}
                        </span>
                      </div>
                      <div className="flex items-center gap-2 mt-1 text-xs text-muted-foreground">
                        <span>{formatDate(backup.created_at)}</span>
                        <span>•</span>
                        <span>{backup.size_formatted}</span>
                        {backup.includes_credentials && (
                          <>
                            <span>•</span>
                            <Badge variant="secondary" className="text-xs">
                              <Lock className="h-3 w-3 mr-1" />
                              Encrypted
                            </Badge>
                          </>
                        )}
                      </div>
                    </div>
                    <div className="flex items-center gap-1 ml-2">
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => handleDownload(backup.filename)}
                        title="Download"
                      >
                        <Download className="h-4 w-4" />
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => {
                          setRestoreFilename(backup.filename);
                          setActiveTab("restore");
                        }}
                        title="Restore"
                      >
                        <RotateCcw className="h-4 w-4" />
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => setDeleteFilename(backup.filename)}
                        title="Delete"
                        className="text-destructive hover:text-destructive"
                      >
                        <Trash2 className="h-4 w-4" />
                      </Button>
                    </div>
                  </div>
                ))}
              </div>
            )}

            {/* Delete confirmation */}
            {deleteFilename && (
              <Alert variant="destructive">
                <AlertTriangle className="h-4 w-4" />
                <AlertDescription className="flex items-center justify-between">
                  <span>Delete {deleteFilename}?</span>
                  <div className="flex gap-2">
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => setDeleteFilename(null)}
                    >
                      Cancel
                    </Button>
                    <Button
                      variant="destructive"
                      size="sm"
                      onClick={() => handleDelete(deleteFilename)}
                      disabled={loading}
                    >
                      Delete
                    </Button>
                  </div>
                </AlertDescription>
              </Alert>
            )}
          </TabsContent>

          <TabsContent value="create" className="space-y-4">
            <Alert>
              <Lock className="h-4 w-4" />
              <AlertDescription>
                Backups are encrypted with your password. Keep it safe - you
                will need it to restore.
              </AlertDescription>
            </Alert>

            <div className="space-y-4">
              <div className="space-y-2">
                <Label htmlFor="create-password">Backup Password</Label>
                <div className="relative">
                  <Input
                    id="create-password"
                    type={showCreatePassword ? "text" : "password"}
                    placeholder="Enter password (min 8 characters)"
                    value={createPassword}
                    onChange={(e) => setCreatePassword(e.target.value)}
                  />
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="absolute right-0 top-0 h-full px-3"
                    onClick={() => setShowCreatePassword(!showCreatePassword)}
                  >
                    {showCreatePassword ? (
                      <EyeOff className="h-4 w-4" />
                    ) : (
                      <Eye className="h-4 w-4" />
                    )}
                  </Button>
                </div>
              </div>

              <div className="space-y-2">
                <Label htmlFor="create-password-confirm">
                  Confirm Password
                </Label>
                <Input
                  id="create-password-confirm"
                  type={showCreatePassword ? "text" : "password"}
                  placeholder="Confirm password"
                  value={createPasswordConfirm}
                  onChange={(e) => setCreatePasswordConfirm(e.target.value)}
                />
              </div>

              <div className="text-sm text-muted-foreground">
                <p>The backup will include:</p>
                <ul className="list-disc list-inside mt-1">
                  <li>Storage bucket configurations with credentials</li>
                  <li>Namespace bucket overrides</li>
                  <li>Catalog configuration snapshot (read-only reference)</li>
                </ul>
              </div>

              <Button
                onClick={handleCreateBackup}
                disabled={
                  loading ||
                  createPassword.length < 8 ||
                  createPassword !== createPasswordConfirm
                }
                className="w-full"
              >
                {loading ? (
                  <Loader2 className="h-4 w-4 animate-spin mr-2" />
                ) : (
                  <Plus className="h-4 w-4 mr-2" />
                )}
                Create Backup
              </Button>
            </div>
          </TabsContent>

          <TabsContent value="restore" className="space-y-4">
            <Alert>
              <AlertTriangle className="h-4 w-4" />
              <AlertDescription>
                Restoring will recreate storage buckets and delete/recreate all
                namespace overrides. Catalog configuration (PostgreSQL
                connection) is environment-based and must be updated manually.
              </AlertDescription>
            </Alert>

            <div className="space-y-4">
              <div className="space-y-2">
                <Label>Select Backup</Label>
                <select
                  className="w-full p-2 border rounded-md bg-background"
                  value={restoreFilename || ""}
                  onChange={(e) => setRestoreFilename(e.target.value || null)}
                >
                  <option value="">Select a backup...</option>
                  {backups.map((backup) => (
                    <option key={backup.filename} value={backup.filename}>
                      {backup.filename} ({backup.size_formatted})
                    </option>
                  ))}
                </select>
              </div>

              <div className="space-y-2">
                <Label htmlFor="restore-password">Backup Password</Label>
                <div className="relative">
                  <Input
                    id="restore-password"
                    type={showRestorePassword ? "text" : "password"}
                    placeholder="Enter the password used when creating backup"
                    value={restorePassword}
                    onChange={(e) => setRestorePassword(e.target.value)}
                  />
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="absolute right-0 top-0 h-full px-3"
                    onClick={() => setShowRestorePassword(!showRestorePassword)}
                  >
                    {showRestorePassword ? (
                      <EyeOff className="h-4 w-4" />
                    ) : (
                      <Eye className="h-4 w-4" />
                    )}
                  </Button>
                </div>
              </div>

              <div className="space-y-3">
                <Label>Restore Options</Label>
                <div className="flex items-center space-x-2">
                  <Checkbox
                    id="restore-buckets"
                    checked={restoreBuckets}
                    onCheckedChange={(checked) =>
                      setRestoreBuckets(checked as boolean)
                    }
                  />
                  <Label htmlFor="restore-buckets" className="font-normal">
                    Restore storage buckets
                  </Label>
                </div>
                <div className="flex items-center space-x-2">
                  <Checkbox
                    id="restore-overrides"
                    checked={restoreOverrides}
                    onCheckedChange={(checked) =>
                      setRestoreOverrides(checked as boolean)
                    }
                  />
                  <Label htmlFor="restore-overrides" className="font-normal">
                    Restore namespace overrides
                  </Label>
                </div>
              </div>

              <Button
                onClick={handleRestore}
                disabled={loading || !restoreFilename || !restorePassword}
                className="w-full"
              >
                {loading ? (
                  <Loader2 className="h-4 w-4 animate-spin mr-2" />
                ) : (
                  <RotateCcw className="h-4 w-4 mr-2" />
                )}
                Restore Backup
              </Button>

              {/* Restore result */}
              {restoreResult && restoreResult.success && (
                <div className="p-4 bg-muted rounded-lg space-y-2">
                  <h4 className="font-medium">Restore Complete</h4>
                  <div className="text-sm space-y-1">
                    <p>Buckets restored: {restoreResult.buckets_restored}</p>
                    <p>Buckets updated: {restoreResult.buckets_updated}</p>
                    <p>Buckets skipped: {restoreResult.buckets_skipped}</p>
                    <p>Overrides restored: {restoreResult.overrides_restored}</p>
                  </div>
                  {restoreResult.warnings.length > 0 && (
                    <div className="mt-2">
                      <p className="text-sm font-medium text-amber-600">
                        Warnings:
                      </p>
                      <ul className="list-disc list-inside text-xs text-muted-foreground">
                        {restoreResult.warnings.map((warning, i) => (
                          <li key={i}>{warning}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              )}
            </div>
          </TabsContent>
        </Tabs>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Close
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
