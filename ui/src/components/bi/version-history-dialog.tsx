"use client";

import { useState, useEffect } from "react";
import { Clock, Loader2, RotateCcw } from "lucide-react";
import { Button } from "@/components/ui/button";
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
import { ScrollArea } from "@/components/ui/scroll-area";
import { Badge } from "@/components/ui/badge";
import { getDashboardVersions, restoreDashboardVersion } from "@/lib/bi-api";
import type { DashboardVersion } from "@/types/bi";

interface VersionHistoryDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  dashboardId: string;
  onRestored: () => void;
}

export function VersionHistoryDialog({
  open,
  onOpenChange,
  dashboardId,
  onRestored,
}: VersionHistoryDialogProps) {
  const [versions, setVersions] = useState<DashboardVersion[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [isRestoring, setIsRestoring] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [restoreVersion, setRestoreVersion] = useState<DashboardVersion | null>(null);

  // Load versions when dialog opens
  useEffect(() => {
    if (open) {
      setIsLoading(true);
      setError(null);

      getDashboardVersions(dashboardId).then((result) => {
        if (result.error) {
          setError(result.error);
        } else if (result.data) {
          setVersions(result.data);
        }
        setIsLoading(false);
      });
    }
  }, [open, dashboardId]);

  const handleRestore = async () => {
    if (!restoreVersion) return;

    setIsRestoring(true);
    setError(null);

    const result = await restoreDashboardVersion(dashboardId, restoreVersion.version, {
      version: restoreVersion.version,
      reason: `Restored to version ${restoreVersion.version}`,
    });

    setIsRestoring(false);
    setRestoreVersion(null);

    if (result.error) {
      setError(result.error);
    } else {
      onRestored();
    }
  };

  const formatDate = (dateString: string) => {
    const date = new Date(dateString);
    return date.toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  };

  const getChangeTypeBadge = (changeType: string) => {
    switch (changeType) {
      case "create":
        return <Badge variant="default">Created</Badge>;
      case "update":
        return <Badge variant="secondary">Updated</Badge>;
      case "restore":
        return <Badge variant="outline">Restored</Badge>;
      default:
        return <Badge>{changeType}</Badge>;
    }
  };

  return (
    <>
      <Dialog open={open} onOpenChange={onOpenChange}>
        <DialogContent className="sm:max-w-[600px]">
          <DialogHeader>
            <DialogTitle>Version History</DialogTitle>
            <DialogDescription>
              View and restore previous versions of this dashboard.
            </DialogDescription>
          </DialogHeader>

          {isLoading ? (
            <div className="flex items-center justify-center py-8">
              <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
            </div>
          ) : error ? (
            <div className="text-center py-8 text-destructive">{error}</div>
          ) : versions.length === 0 ? (
            <div className="text-center py-8 text-muted-foreground">
              No version history available
            </div>
          ) : (
            <ScrollArea className="h-[400px] pr-4">
              <div className="space-y-4">
                {versions.map((version, index) => (
                  <div
                    key={version.id}
                    className="flex items-start justify-between border rounded-lg p-4"
                  >
                    <div className="space-y-1">
                      <div className="flex items-center gap-2">
                        <span className="font-medium">Version {version.version}</span>
                        {getChangeTypeBadge(version.change_type)}
                        {index === 0 && (
                          <Badge variant="outline" className="text-green-600">
                            Current
                          </Badge>
                        )}
                      </div>
                      <div className="flex items-center gap-1 text-sm text-muted-foreground">
                        <Clock className="h-3 w-3" />
                        <span>{formatDate(version.changed_at)}</span>
                      </div>
                      {version.change_reason && (
                        <p className="text-sm text-muted-foreground">
                          {version.change_reason}
                        </p>
                      )}
                    </div>
                    {index !== 0 && (
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => setRestoreVersion(version)}
                      >
                        <RotateCcw className="h-4 w-4 mr-2" />
                        Restore
                      </Button>
                    )}
                  </div>
                ))}
              </div>
            </ScrollArea>
          )}
        </DialogContent>
      </Dialog>

      <AlertDialog
        open={!!restoreVersion}
        onOpenChange={(open) => !open && setRestoreVersion(null)}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Restore Version</AlertDialogTitle>
            <AlertDialogDescription>
              Are you sure you want to restore to version {restoreVersion?.version}? This will
              replace the current dashboard configuration.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={isRestoring}>Cancel</AlertDialogCancel>
            <AlertDialogAction onClick={handleRestore} disabled={isRestoring}>
              {isRestoring && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              Restore
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}
