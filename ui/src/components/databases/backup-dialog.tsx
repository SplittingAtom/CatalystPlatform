"use client";

import { useState, useEffect, useCallback } from "react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Badge } from "@/components/ui/badge";
import {
  Download,
  Upload,
  Trash2,
  Loader2,
  HardDrive,
  AlertTriangle,
} from "lucide-react";
import { listBackups, createBackup, restoreBackup, deleteBackup } from "@/lib/databases-api";
import type { BackupInfo, DatabaseInfo } from "@/types/databases";

interface BackupDialogProps {
  database: DatabaseInfo | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export function BackupDialog({ database, open, onOpenChange }: BackupDialogProps) {
  const [backups, setBackups] = useState<BackupInfo[]>([]);
  const [loading, setLoading] = useState(false);
  const [actionLoading, setActionLoading] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);

  // Confirm dialogs
  const [restoreConfirm, setRestoreConfirm] = useState<BackupInfo | null>(null);
  const [deleteConfirm, setDeleteConfirm] = useState<BackupInfo | null>(null);

  const loadBackups = useCallback(async () => {
    if (!database) return;

    setLoading(true);
    setError(null);

    const result = await listBackups(database.id);
    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      setBackups(result.data.backups);
    }

    setLoading(false);
  }, [database]);

  useEffect(() => {
    if (open && database) {
      loadBackups();
      setSuccessMessage(null);
    }
  }, [open, database, loadBackups]);

  const handleCreateBackup = async () => {
    if (!database) return;

    setActionLoading("create");
    setError(null);
    setSuccessMessage(null);

    const result = await createBackup(database.id);

    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      if (result.data.success && result.data.backup) {
        setSuccessMessage(
          `Backup created: ${result.data.backup.filename} (${result.data.backup.size_formatted})`
        );
        await loadBackups();
      } else {
        setError(result.data.error || "Backup failed");
      }
    }

    setActionLoading(null);
  };

  const handleRestore = async (backup: BackupInfo) => {
    if (!database) return;

    setRestoreConfirm(null);
    setActionLoading(`restore-${backup.filename}`);
    setError(null);
    setSuccessMessage(null);

    const result = await restoreBackup(database.id, backup.filename);

    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      if (result.data.success) {
        setSuccessMessage(result.data.message);
      } else {
        setError(result.data.error || "Restore failed");
      }
    }

    setActionLoading(null);
  };

  const handleDelete = async (backup: BackupInfo) => {
    if (!database) return;

    setDeleteConfirm(null);
    setActionLoading(`delete-${backup.filename}`);
    setError(null);
    setSuccessMessage(null);

    const result = await deleteBackup(database.id, backup.filename);

    if (result.error) {
      setError(result.error);
    } else if (result.data?.success) {
      setSuccessMessage(`Backup deleted: ${backup.filename}`);
      await loadBackups();
    }

    setActionLoading(null);
  };

  const formatDate = (dateStr: string) => {
    return new Date(dateStr).toLocaleString();
  };

  if (!database) return null;

  return (
    <>
      <Dialog open={open} onOpenChange={onOpenChange}>
        <DialogContent className="max-w-2xl">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <HardDrive className="h-5 w-5" />
              Backups - {database.name}
            </DialogTitle>
            <DialogDescription>
              Manage database backups. Backups are stored locally in the backups folder.
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-4">
            {/* Actions */}
            <div className="flex items-center justify-between">
              <Button
                onClick={handleCreateBackup}
                disabled={actionLoading !== null || database.status !== "online"}
              >
                {actionLoading === "create" ? (
                  <Loader2 className="h-4 w-4 mr-2 animate-spin" />
                ) : (
                  <Download className="h-4 w-4 mr-2" />
                )}
                Create Backup
              </Button>

              {database.status !== "online" && (
                <Badge variant="outline" className="text-yellow-600">
                  Database offline - backup unavailable
                </Badge>
              )}
            </div>

            {/* Messages */}
            {error && (
              <div className="p-3 bg-red-500/10 border border-red-500/20 rounded-md text-red-600 text-sm">
                {error}
              </div>
            )}

            {successMessage && (
              <div className="p-3 bg-green-500/10 border border-green-500/20 rounded-md text-green-600 text-sm">
                {successMessage}
              </div>
            )}

            {/* Backup List */}
            {loading ? (
              <div className="flex items-center justify-center py-8">
                <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
              </div>
            ) : backups.length === 0 ? (
              <div className="text-center py-8 text-muted-foreground">
                No backups available. Create your first backup above.
              </div>
            ) : (
              <div className="overflow-x-auto rounded-md border max-h-80 overflow-y-auto">
                <Table className="min-w-[600px]">
                  <TableHeader>
                    <TableRow>
                      <TableHead>Filename</TableHead>
                      <TableHead>Created</TableHead>
                      <TableHead>Size</TableHead>
                      <TableHead className="text-right">Actions</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {backups.map((backup) => (
                      <TableRow key={backup.filename}>
                        <TableCell className="font-mono text-xs">
                          {backup.filename}
                        </TableCell>
                        <TableCell className="text-sm">
                          {formatDate(backup.created_at)}
                        </TableCell>
                        <TableCell className="text-sm">
                          {backup.size_formatted}
                        </TableCell>
                        <TableCell className="text-right">
                          <div className="flex items-center justify-end gap-1">
                            <Button
                              variant="ghost"
                              size="icon"
                              onClick={() => setRestoreConfirm(backup)}
                              disabled={actionLoading !== null || database.status !== "online"}
                              title="Restore from this backup"
                              aria-label="Restore from this backup"
                            >
                              {actionLoading === `restore-${backup.filename}` ? (
                                <Loader2 className="h-4 w-4 animate-spin" />
                              ) : (
                                <Upload className="h-4 w-4" />
                              )}
                            </Button>
                            <Button
                              variant="ghost"
                              size="icon"
                              onClick={() => setDeleteConfirm(backup)}
                              disabled={actionLoading !== null}
                              title="Delete this backup"
                              aria-label="Delete this backup"
                            >
                              {actionLoading === `delete-${backup.filename}` ? (
                                <Loader2 className="h-4 w-4 animate-spin" />
                              ) : (
                                <Trash2 className="h-4 w-4 text-red-500" />
                              )}
                            </Button>
                          </div>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
          </div>
        </DialogContent>
      </Dialog>

      {/* Restore Confirmation */}
      <AlertDialog open={!!restoreConfirm} onOpenChange={() => setRestoreConfirm(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle className="flex items-center gap-2">
              <AlertTriangle className="h-5 w-5 text-yellow-500" />
              Confirm Restore
            </AlertDialogTitle>
            <AlertDialogDescription className="space-y-2">
              <p>
                Are you sure you want to restore <strong>{database.name}</strong> from this backup?
              </p>
              <p className="font-mono text-xs bg-muted p-2 rounded">
                {restoreConfirm?.filename}
              </p>
              <p className="text-yellow-600 font-medium">
                Warning: This will drop all existing data and replace it with the backup contents.
              </p>
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => restoreConfirm && handleRestore(restoreConfirm)}
              className="bg-yellow-600 hover:bg-yellow-700"
            >
              Restore Database
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {/* Delete Confirmation */}
      <AlertDialog open={!!deleteConfirm} onOpenChange={() => setDeleteConfirm(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete Backup</AlertDialogTitle>
            <AlertDialogDescription className="space-y-2">
              <p>Are you sure you want to delete this backup?</p>
              <p className="font-mono text-xs bg-muted p-2 rounded">
                {deleteConfirm?.filename}
              </p>
              <p className="text-muted-foreground">This action cannot be undone.</p>
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => deleteConfirm && handleDelete(deleteConfirm)}
              className="bg-red-600 hover:bg-red-700"
            >
              Delete
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}
