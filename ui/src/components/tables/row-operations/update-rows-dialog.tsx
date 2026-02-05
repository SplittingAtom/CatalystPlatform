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
import { Textarea } from "@/components/ui/textarea";
import { Checkbox } from "@/components/ui/checkbox";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Loader2, AlertTriangle, RefreshCw, Search, CheckCircle2, Plus, X } from "lucide-react";
import { executeSql, overwriteRows } from "@/lib/api";
import type { ColumnDefinition } from "@/types/tables";

interface UpdateRowsDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  namespace: string;
  tableName: string;
  columns: ColumnDefinition[];
  onSuccess: () => void;
}

interface ColumnUpdate {
  id: string;
  column: string;
  value: string;
}

export function UpdateRowsDialog({
  open,
  onOpenChange,
  namespace,
  tableName,
  columns,
  onSuccess,
}: UpdateRowsDialogProps) {
  const [filter, setFilter] = useState("");
  const [columnUpdates, setColumnUpdates] = useState<ColumnUpdate[]>([
    { id: "1", column: "", value: "" },
  ]);
  const [confirmed, setConfirmed] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Preview state
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewCount, setPreviewCount] = useState<number | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);

  // Reset form when dialog opens
  useEffect(() => {
    if (open) {
      setFilter("");
      setColumnUpdates([{ id: "1", column: "", value: "" }]);
      setConfirmed(false);
      setError(null);
      setPreviewCount(null);
      setPreviewError(null);
    }
  }, [open]);

  // Reset preview when filter changes
  useEffect(() => {
    setPreviewCount(null);
    setPreviewError(null);
  }, [filter]);

  const validUpdates = columnUpdates.filter(
    (u) => u.column && u.value.trim() !== ""
  );
  const isValid =
    filter.trim().length > 0 && validUpdates.length > 0 && confirmed;
  const hasPreview = previewCount !== null;

  function addColumnUpdate() {
    setColumnUpdates((prev) => [
      ...prev,
      { id: String(Date.now()), column: "", value: "" },
    ]);
  }

  function removeColumnUpdate(id: string) {
    setColumnUpdates((prev) => prev.filter((u) => u.id !== id));
  }

  function updateColumnUpdate(
    id: string,
    field: "column" | "value",
    value: string
  ) {
    setColumnUpdates((prev) =>
      prev.map((u) => (u.id === id ? { ...u, [field]: value } : u))
    );
  }

  async function handlePreview() {
    if (!filter.trim()) return;

    setPreviewLoading(true);
    setPreviewError(null);
    setPreviewCount(null);

    const countSql = `SELECT COUNT(*) as count FROM ${namespace}.${tableName} WHERE ${filter.trim()}`;
    const result = await executeSql(countSql);

    setPreviewLoading(false);

    if (result.error) {
      setPreviewError(result.error);
      return;
    }

    if (result.data) {
      const countArray = result.data.data?.count;
      if (Array.isArray(countArray) && countArray.length > 0) {
        setPreviewCount(Number(countArray[0]));
      } else {
        setPreviewError("Could not determine row count");
      }
    }
  }

  async function handleUpdate() {
    if (!isValid) return;

    setLoading(true);
    setError(null);

    try {
      // Step 1: Fetch existing rows matching the filter
      const fetchSql = `SELECT * FROM ${namespace}.${tableName} WHERE ${filter.trim()}`;
      const fetchResult = await executeSql(fetchSql);

      if (fetchResult.error) {
        setError(`Failed to fetch rows: ${fetchResult.error}`);
        setLoading(false);
        return;
      }

      if (!fetchResult.data || fetchResult.data.row_count === 0) {
        setError("No rows match the filter");
        setLoading(false);
        return;
      }

      // Step 2: Apply column updates to the data
      const data = { ...fetchResult.data.data };

      for (const update of validUpdates) {
        if (data[update.column]) {
          // Get the column type to properly format the value
          const columnDef = columns.find((c) => c.name === update.column);
          const numRows = (data[update.column] as unknown[]).length;

          // Create array of new values
          let newValue: unknown = update.value;

          // Parse based on column type
          if (columnDef) {
            const type = columnDef.type.toLowerCase();
            if (
              type === "int" ||
              type === "integer" ||
              type === "long" ||
              type === "bigint"
            ) {
              newValue = parseInt(update.value, 10);
              if (isNaN(newValue as number)) {
                setError(`Invalid integer value for column ${update.column}`);
                setLoading(false);
                return;
              }
            } else if (type === "float" || type === "double") {
              newValue = parseFloat(update.value);
              if (isNaN(newValue as number)) {
                setError(`Invalid number value for column ${update.column}`);
                setLoading(false);
                return;
              }
            } else if (type === "boolean") {
              newValue =
                update.value.toLowerCase() === "true" ||
                update.value === "1";
            }
            // For string, date, timestamp - keep as string
          }

          // Replace all values in the column
          data[update.column] = Array(numRows).fill(newValue);
        }
      }

      // Step 3: Overwrite matching rows with updated data
      const overwriteResult = await overwriteRows(namespace, tableName, {
        filter: filter.trim(),
        data: data as Record<string, unknown[]>,
      });

      setLoading(false);

      if (overwriteResult.error) {
        setError(overwriteResult.error);
        return;
      }

      if (overwriteResult.data?.success) {
        onSuccess();
        onOpenChange(false);
      }
    } catch (err) {
      setLoading(false);
      setError(err instanceof Error ? err.message : "Update failed");
    }
  }

  // Get columns not already selected
  const availableColumns = columns.filter(
    (c) => !columnUpdates.some((u) => u.column === c.name && u.column !== "")
  );

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[600px] max-h-[85vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <RefreshCw className="h-5 w-5" />
            Update Rows
          </DialogTitle>
          <DialogDescription>
            Update column values for rows matching a filter in{" "}
            <code className="font-mono text-xs bg-muted px-1 py-0.5 rounded">
              {namespace}.{tableName}
            </code>
          </DialogDescription>
        </DialogHeader>

        <div className="grid gap-4 py-4">
          <Alert className="bg-blue-50 dark:bg-blue-950/20 border-blue-200 dark:border-blue-800">
            <AlertTriangle className="h-4 w-4 text-blue-600" />
            <AlertDescription className="text-blue-800 dark:text-blue-200">
              This operation fetches matching rows, updates column values, and
              overwrites them. Large datasets may take time to process.
            </AlertDescription>
          </Alert>

          {/* Filter Expression */}
          <div className="grid gap-2">
            <Label htmlFor="filter">Filter Expression (SQL WHERE clause)</Label>
            <Textarea
              id="filter"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              placeholder={`e.g., status = 'pending' AND created_at < '2024-01-01'`}
              className="font-mono resize-none"
              rows={2}
            />
          </div>

          {/* Preview Section */}
          <div className="flex items-center gap-3">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={handlePreview}
              disabled={!filter.trim() || previewLoading}
            >
              {previewLoading ? (
                <Loader2 className="mr-2 h-4 w-4 animate-spin" />
              ) : (
                <Search className="mr-2 h-4 w-4" />
              )}
              Preview
            </Button>

            {hasPreview && !previewError && (
              <div className="flex items-center gap-2 text-sm">
                <CheckCircle2 className="h-4 w-4 text-green-600" />
                <span>
                  <strong className="font-semibold">
                    {previewCount?.toLocaleString()}
                  </strong>{" "}
                  {previewCount === 1 ? "row" : "rows"} will be updated
                </span>
              </div>
            )}
          </div>

          {previewError && (
            <Alert variant="destructive" className="py-2">
              <AlertTriangle className="h-4 w-4" />
              <AlertDescription className="text-sm">
                Preview failed: {previewError}
              </AlertDescription>
            </Alert>
          )}

          {/* Column Updates */}
          <div className="grid gap-3">
            <div className="flex items-center justify-between">
              <Label>Column Values to Update</Label>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={addColumnUpdate}
                disabled={availableColumns.length === 0}
              >
                <Plus className="mr-1 h-3.5 w-3.5" />
                Add Column
              </Button>
            </div>

            <div className="space-y-2">
              {columnUpdates.map((update, index) => (
                <div key={update.id} className="flex items-center gap-2">
                  <Select
                    value={update.column}
                    onValueChange={(value) =>
                      updateColumnUpdate(update.id, "column", value)
                    }
                  >
                    <SelectTrigger className="w-[180px]">
                      <SelectValue placeholder="Select column" />
                    </SelectTrigger>
                    <SelectContent>
                      {columns
                        .filter(
                          (c) =>
                            c.name === update.column ||
                            !columnUpdates.some(
                              (u) => u.column === c.name && u.id !== update.id
                            )
                        )
                        .map((col) => (
                          <SelectItem key={col.field_id} value={col.name}>
                            {col.name}{" "}
                            <span className="text-muted-foreground text-xs">
                              ({col.type})
                            </span>
                          </SelectItem>
                        ))}
                    </SelectContent>
                  </Select>

                  <span className="text-muted-foreground">=</span>

                  <Input
                    value={update.value}
                    onChange={(e) =>
                      updateColumnUpdate(update.id, "value", e.target.value)
                    }
                    placeholder="New value"
                    className="flex-1"
                  />

                  {columnUpdates.length > 1 && (
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      className="h-8 w-8"
                      onClick={() => removeColumnUpdate(update.id)}
                      aria-label="Remove column update"
                    >
                      <X className="h-4 w-4" />
                    </Button>
                  )}
                </div>
              ))}
            </div>

            <p className="text-xs text-muted-foreground">
              String values should not include quotes. Dates use ISO format
              (YYYY-MM-DD).
            </p>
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
                I understand this will modify matching rows
              </label>
              <p className="text-xs text-muted-foreground">
                Changes can be reverted by rolling back to a previous snapshot.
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
          <Button onClick={handleUpdate} disabled={!isValid || loading}>
            {loading && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            Update{" "}
            {hasPreview && previewCount !== null
              ? `${previewCount.toLocaleString()} Rows`
              : "Rows"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
