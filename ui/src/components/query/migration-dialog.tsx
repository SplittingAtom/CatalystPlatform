"use client";

import { useState } from "react";
import { Database, Upload, AlertTriangle, CheckCircle, XCircle } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  migrateLegacyQueries,
  skipMigration,
  clearLegacyQueries,
  type LegacySavedQuery,
} from "./migration-utils";

interface MigrationDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  legacyQueries: LegacySavedQuery[];
  onMigrationComplete: () => void;
}

type MigrationState = "pending" | "migrating" | "success" | "partial" | "error";

export function MigrationDialog({
  open,
  onOpenChange,
  legacyQueries,
  onMigrationComplete,
}: MigrationDialogProps) {
  const [state, setState] = useState<MigrationState>("pending");
  const [result, setResult] = useState<{
    success: number;
    failed: number;
    errors: string[];
  } | null>(null);

  async function handleMigrate() {
    setState("migrating");
    const migrationResult = await migrateLegacyQueries();
    setResult(migrationResult);

    if (migrationResult.failed === 0) {
      setState("success");
      // Optionally clear legacy data after successful migration
      clearLegacyQueries();
    } else if (migrationResult.success > 0) {
      setState("partial");
    } else {
      setState("error");
    }
  }

  function handleSkip() {
    skipMigration();
    onOpenChange(false);
  }

  function handleClose() {
    if (state === "success" || state === "partial") {
      onMigrationComplete();
    }
    onOpenChange(false);
    // Reset state for next time
    setState("pending");
    setResult(null);
  }

  return (
    <Dialog open={open} onOpenChange={handleClose}>
      <DialogContent className="sm:max-w-[500px]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Database className="h-5 w-5" />
            Migrate Saved Queries
          </DialogTitle>
          <DialogDescription>
            {state === "pending" && (
              <>
                We found <strong>{legacyQueries.length}</strong> saved queries stored
                locally in your browser. Would you like to migrate them to the cloud?
              </>
            )}
            {state === "migrating" && "Migrating your queries..."}
            {state === "success" && "Migration completed successfully!"}
            {state === "partial" && "Migration completed with some errors."}
            {state === "error" && "Migration failed."}
          </DialogDescription>
        </DialogHeader>

        <div className="py-4">
          {state === "pending" && (
            <div className="space-y-4">
              <div className="bg-muted/50 rounded-lg p-4 space-y-2">
                <h4 className="text-sm font-medium flex items-center gap-2">
                  <Upload className="h-4 w-4" />
                  Benefits of migration
                </h4>
                <ul className="text-sm text-muted-foreground space-y-1 ml-6 list-disc">
                  <li>Access queries from any device</li>
                  <li>Share queries with your team</li>
                  <li>Version history for changes</li>
                  <li>Organize with tags and folders</li>
                </ul>
              </div>

              <div className="border rounded-lg p-3">
                <p className="text-xs text-muted-foreground mb-2">
                  Queries to migrate:
                </p>
                <ScrollArea className="h-32">
                  <ul className="space-y-1">
                    {legacyQueries.map((query) => (
                      <li
                        key={query.id}
                        className="text-sm flex items-center gap-2"
                      >
                        <span className="w-2 h-2 bg-primary rounded-full flex-shrink-0" />
                        <span className="truncate">{query.name}</span>
                        {query.folder && (
                          <span className="text-xs text-muted-foreground">
                            ({query.folder})
                          </span>
                        )}
                      </li>
                    ))}
                  </ul>
                </ScrollArea>
              </div>
            </div>
          )}

          {state === "migrating" && (
            <div className="flex flex-col items-center justify-center py-8">
              <div className="h-8 w-8 border-2 border-primary border-t-transparent rounded-full animate-spin" />
              <p className="mt-4 text-sm text-muted-foreground">
                Please wait while we migrate your queries...
              </p>
            </div>
          )}

          {state === "success" && result && (
            <div className="flex flex-col items-center justify-center py-8 space-y-4">
              <CheckCircle className="h-12 w-12 text-green-500" />
              <p className="text-center">
                Successfully migrated <strong>{result.success}</strong> queries
                to the cloud.
              </p>
            </div>
          )}

          {state === "partial" && result && (
            <div className="space-y-4">
              <div className="flex items-center gap-3 p-3 bg-yellow-500/10 border border-yellow-500/20 rounded-lg">
                <AlertTriangle className="h-5 w-5 text-yellow-500 flex-shrink-0" />
                <div>
                  <p className="text-sm font-medium">
                    Migrated {result.success} of {result.success + result.failed} queries
                  </p>
                  <p className="text-xs text-muted-foreground">
                    {result.failed} queries could not be migrated.
                  </p>
                </div>
              </div>
              {result.errors.length > 0 && (
                <ScrollArea className="h-24 border rounded-lg p-2">
                  <ul className="space-y-1 text-xs text-destructive">
                    {result.errors.map((error, i) => (
                      <li key={i}>{error}</li>
                    ))}
                  </ul>
                </ScrollArea>
              )}
            </div>
          )}

          {state === "error" && result && (
            <div className="space-y-4">
              <div className="flex items-center gap-3 p-3 bg-destructive/10 border border-destructive/20 rounded-lg">
                <XCircle className="h-5 w-5 text-destructive flex-shrink-0" />
                <div>
                  <p className="text-sm font-medium">Migration failed</p>
                  <p className="text-xs text-muted-foreground">
                    None of the queries could be migrated.
                  </p>
                </div>
              </div>
              {result.errors.length > 0 && (
                <ScrollArea className="h-24 border rounded-lg p-2">
                  <ul className="space-y-1 text-xs text-destructive">
                    {result.errors.map((error, i) => (
                      <li key={i}>{error}</li>
                    ))}
                  </ul>
                </ScrollArea>
              )}
            </div>
          )}
        </div>

        <DialogFooter>
          {state === "pending" && (
            <>
              <Button variant="outline" onClick={handleSkip}>
                Skip for now
              </Button>
              <Button onClick={handleMigrate}>
                <Upload className="h-4 w-4 mr-2" />
                Migrate Queries
              </Button>
            </>
          )}
          {state === "migrating" && (
            <Button disabled>
              <div className="h-4 w-4 border-2 border-primary-foreground border-t-transparent rounded-full animate-spin mr-2" />
              Migrating...
            </Button>
          )}
          {(state === "success" || state === "partial" || state === "error") && (
            <Button onClick={handleClose}>Close</Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
