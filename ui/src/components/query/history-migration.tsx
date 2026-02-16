"use client";

import { useState } from "react";
import { Database, Upload, CheckCircle, XCircle } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { bulkImportHistory } from "@/lib/query-history-api";
import type { QueryHistoryCreateRequest } from "@/types/query-history";

import { STORAGE_KEYS } from "@/lib/constants";

const HISTORY_STORAGE_KEY = STORAGE_KEYS.QUERY_HISTORY;
const MIGRATED_FLAG = STORAGE_KEYS.HISTORY_MIGRATED;

interface LocalHistoryItem {
  id: string;
  sql: string;
  executedAt: string;
  rowCount: number | null;
  durationMs: number | null;
  status: "success" | "error";
  errorMessage?: string;
}

export function hasLocalHistory(): boolean {
  if (typeof window === "undefined") return false;
  if (localStorage.getItem(MIGRATED_FLAG)) return false;
  const stored = localStorage.getItem(HISTORY_STORAGE_KEY);
  if (!stored) return false;
  try {
    const items = JSON.parse(stored);
    return Array.isArray(items) && items.length > 0;
  } catch {
    return false;
  }
}

function getLocalHistoryItems(): LocalHistoryItem[] {
  const stored = localStorage.getItem(HISTORY_STORAGE_KEY);
  if (!stored) return [];
  try {
    const items = JSON.parse(stored);
    return Array.isArray(items) ? items : [];
  } catch {
    return [];
  }
}

interface HistoryMigrationDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onMigrationComplete: () => void;
}

type MigrationState = "pending" | "migrating" | "success" | "error";

export function HistoryMigrationDialog({
  open,
  onOpenChange,
  onMigrationComplete,
}: HistoryMigrationDialogProps) {
  const [state, setState] = useState<MigrationState>("pending");
  const [importCount, setImportCount] = useState(0);
  const [errorMsg, setErrorMsg] = useState("");

  const localItems = getLocalHistoryItems();

  async function handleMigrate() {
    setState("migrating");
    try {
      const items: QueryHistoryCreateRequest[] = localItems.map((item) => ({
        sql: item.sql,
        status: item.status,
        rowCount: item.rowCount,
        durationMs: item.durationMs,
        errorMessage: item.errorMessage,
        backend: "duckdb",
        tablesReferenced: [],
        executedAt: item.executedAt,
      }));

      const result = await bulkImportHistory(items);
      setImportCount(result.imported);
      setState("success");
      localStorage.setItem(MIGRATED_FLAG, "true");
      localStorage.removeItem(HISTORY_STORAGE_KEY);
    } catch (err) {
      setErrorMsg(String(err));
      setState("error");
    }
  }

  function handleSkip() {
    localStorage.setItem(MIGRATED_FLAG, "true");
    onOpenChange(false);
  }

  function handleClose() {
    if (state === "success") {
      onMigrationComplete();
    }
    onOpenChange(false);
    setState("pending");
    setImportCount(0);
    setErrorMsg("");
  }

  return (
    <Dialog open={open} onOpenChange={handleClose}>
      <DialogContent className="sm:max-w-[420px]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Database className="h-5 w-5" />
            Migrate Query History
          </DialogTitle>
          <DialogDescription>
            {state === "pending" && (
              <>
                Found <strong>{localItems.length}</strong> queries stored locally.
                Migrate them to the server for persistent storage?
              </>
            )}
            {state === "migrating" && "Importing your query history..."}
            {state === "success" && "Migration completed successfully!"}
            {state === "error" && "Migration failed."}
          </DialogDescription>
        </DialogHeader>

        <div className="py-4">
          {state === "pending" && (
            <div className="bg-muted/50 rounded-lg p-4 space-y-2">
              <h4 className="text-sm font-medium flex items-center gap-2">
                <Upload className="h-4 w-4" />
                Benefits of migration
              </h4>
              <ul className="text-sm text-muted-foreground space-y-1 ml-6 list-disc">
                <li>No 100-item limit</li>
                <li>Advanced filtering and search</li>
                <li>Analytics on your queries</li>
                <li>Export as CSV or JSON</li>
              </ul>
            </div>
          )}

          {state === "migrating" && (
            <div className="flex flex-col items-center justify-center py-8">
              <div className="h-8 w-8 border-2 border-primary border-t-transparent rounded-full animate-spin" />
              <p className="mt-4 text-sm text-muted-foreground">
                Importing {localItems.length} queries...
              </p>
            </div>
          )}

          {state === "success" && (
            <div className="flex flex-col items-center justify-center py-8 space-y-4">
              <CheckCircle className="h-12 w-12 text-green-500" />
              <p className="text-center">
                Imported <strong>{importCount}</strong> queries to server.
              </p>
            </div>
          )}

          {state === "error" && (
            <div className="flex items-center gap-3 p-3 bg-destructive/10 border border-destructive/20 rounded-lg">
              <XCircle className="h-5 w-5 text-destructive flex-shrink-0" />
              <p className="text-sm">{errorMsg}</p>
            </div>
          )}
        </div>

        <DialogFooter>
          {state === "pending" && (
            <>
              <Button variant="outline" onClick={handleSkip}>
                Skip
              </Button>
              <Button onClick={handleMigrate}>
                <Upload className="h-4 w-4 mr-2" />
                Migrate
              </Button>
            </>
          )}
          {state === "migrating" && (
            <Button disabled>
              <div className="h-4 w-4 border-2 border-primary-foreground border-t-transparent rounded-full animate-spin mr-2" />
              Importing...
            </Button>
          )}
          {(state === "success" || state === "error") && (
            <Button onClick={handleClose}>Close</Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
