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
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Checkbox } from "@/components/ui/checkbox";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Loader2, AlertTriangle, Trash2 } from "lucide-react";
import { deleteRows } from "@/lib/api";
import type { ColumnDefinition } from "@/types/tables";

interface DeleteRowsDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  namespace: string;
  tableName: string;
  columns: ColumnDefinition[];
  onSuccess: () => void;
}

export function DeleteRowsDialog({
  open,
  onOpenChange,
  namespace,
  tableName,
  columns,
  onSuccess,
}: DeleteRowsDialogProps) {
  const [filter, setFilter] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Reset form when dialog opens
  useEffect(() => {
    if (open) {
      setFilter("");
      setConfirmed(false);
      setError(null);
    }
  }, [open]);

  const isValid = filter.trim().length > 0 && confirmed;

  async function handleDelete() {
    if (!isValid) return;

    setLoading(true);
    setError(null);

    const result = await deleteRows(namespace, tableName, {
      filter: filter.trim(),
      confirm: true,
    });

    setLoading(false);

    if (result.error) {
      setError(result.error);
      return;
    }

    if (result.data?.success) {
      onSuccess();
      onOpenChange(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[500px]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Trash2 className="h-5 w-5 text-destructive" />
            Delete Rows
          </DialogTitle>
          <DialogDescription>
            Delete rows matching a filter from{" "}
            <code className="font-mono text-xs bg-muted px-1 py-0.5 rounded">
              {namespace}.{tableName}
            </code>
          </DialogDescription>
        </DialogHeader>

        <div className="grid gap-4 py-4">
          <Alert className="bg-amber-50 dark:bg-amber-950/20 border-amber-200 dark:border-amber-800">
            <AlertTriangle className="h-4 w-4 text-amber-600" />
            <AlertDescription className="text-amber-800 dark:text-amber-200">
              This operation permanently deletes matching rows. You can recover
              data by rolling back to a previous snapshot.
            </AlertDescription>
          </Alert>

          {/* Filter Expression */}
          <div className="grid gap-2">
            <Label htmlFor="filter">Filter Expression (SQL WHERE clause)</Label>
            <Textarea
              id="filter"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              placeholder={`e.g., year < 2000 OR status = 'inactive'`}
              className="font-mono resize-none"
              rows={3}
            />
            <p className="text-xs text-muted-foreground">
              Available columns:{" "}
              {columns.slice(0, 5).map((c) => c.name).join(", ")}
              {columns.length > 5 && `, ... (${columns.length - 5} more)`}
            </p>
          </div>

          {/* Examples */}
          <div className="text-sm text-muted-foreground space-y-1">
            <p className="font-medium">Examples:</p>
            <ul className="list-disc list-inside space-y-0.5 text-xs">
              <li><code className="bg-muted px-1 rounded">created_at &lt; &apos;2023-01-01&apos;</code></li>
              <li><code className="bg-muted px-1 rounded">status = &apos;deleted&apos;</code></li>
              <li><code className="bg-muted px-1 rounded">id IN (1, 2, 3)</code></li>
            </ul>
          </div>

          {/* Confirmation Checkbox */}
          <div className="flex items-start space-x-2">
            <Checkbox
              id="confirm"
              checked={confirmed}
              onCheckedChange={(checked) => setConfirmed(checked === true)}
            />
            <div className="grid gap-1.5 leading-none">
              <label
                htmlFor="confirm"
                className="text-sm font-medium leading-none peer-disabled:cursor-not-allowed peer-disabled:opacity-70"
              >
                I understand this will permanently delete matching rows
              </label>
              <p className="text-xs text-muted-foreground">
                This action cannot be undone without a snapshot rollback.
              </p>
            </div>
          </div>

          {error && (
            <Alert variant="destructive">
              <AlertTriangle className="h-4 w-4" />
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            variant="destructive"
            onClick={handleDelete}
            disabled={!isValid || loading}
          >
            {loading && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            Delete Rows
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
