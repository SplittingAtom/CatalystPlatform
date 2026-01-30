"use client";

import { useState } from "react";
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
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Loader2, AlertTriangle } from "lucide-react";
import { dropColumn } from "@/lib/api";
import type { ColumnDefinition } from "@/types/tables";

interface DropColumnDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  namespace: string;
  tableName: string;
  column: ColumnDefinition | null;
  onSuccess: (newSchema: ColumnDefinition[]) => void;
}

export function DropColumnDialog({
  open,
  onOpenChange,
  namespace,
  tableName,
  column,
  onSuccess,
}: DropColumnDialogProps) {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!column) return null;

  async function handleConfirm() {
    if (!column) return;

    setLoading(true);
    setError(null);

    const result = await dropColumn(namespace, tableName, column.name);

    setLoading(false);

    if (result.error) {
      setError(result.error);
      return;
    }

    if (result.data) {
      onSuccess(result.data.schema);
      onOpenChange(false);
    }
  }

  return (
    <AlertDialog open={open} onOpenChange={onOpenChange}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle className="flex items-center gap-2">
            <AlertTriangle className="h-5 w-5 text-destructive" />
            Drop Column
          </AlertDialogTitle>
          <AlertDialogDescription className="space-y-3">
            <p>
              Are you sure you want to drop the column{" "}
              <code className="font-mono text-sm bg-muted px-1 py-0.5 rounded">
                {column.name}
              </code>{" "}
              from{" "}
              <code className="font-mono text-sm bg-muted px-1 py-0.5 rounded">
                {namespace}.{tableName}
              </code>
              ?
            </p>
            <p className="text-amber-600 dark:text-amber-400">
              This operation cannot be undone. All data in this column will be
              lost. You can recover by rolling back to a previous snapshot.
            </p>
          </AlertDialogDescription>
        </AlertDialogHeader>

        {error && (
          <Alert variant="destructive">
            <AlertTriangle className="h-4 w-4" />
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}

        <AlertDialogFooter>
          <AlertDialogCancel disabled={loading}>Cancel</AlertDialogCancel>
          <AlertDialogAction
            onClick={(e) => {
              e.preventDefault();
              handleConfirm();
            }}
            disabled={loading}
            className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
          >
            {loading && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            Drop Column
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
