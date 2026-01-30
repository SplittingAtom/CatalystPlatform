"use client";

/**
 * Create Table Dialog
 * Dialog for creating an Iceberg table from query results (CTAS)
 */

import { useState, useEffect } from "react";
import { Loader2, Plus, Replace, ListPlus, AlertCircle, CheckCircle2 } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { TableSelector } from "@/components/ingestion/table-selector";
import {
  PartitionConfigPanel,
  PartitionFieldConfig,
} from "@/components/shared/partition-config-panel";
import { createTableFromQuery, QueryResult } from "@/lib/api";

interface CreateTableDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  sql: string;
  result: QueryResult | null;
  onSuccess?: (tableName: string, rowCount: number) => void;
}

type Mode = "create" | "replace" | "append";

// Validation pattern for table name parts
const NAME_PATTERN = /^[a-z][a-z0-9_]*$/;

export function CreateTableDialog({
  open,
  onOpenChange,
  sql,
  result,
  onSuccess,
}: CreateTableDialogProps) {
  // Create new form state
  const [domain, setDomain] = useState("");
  const [database, setDatabase] = useState("");
  const [tableName, setTableName] = useState("");
  const [partitionFields, setPartitionFields] = useState<PartitionFieldConfig[]>([]);

  // Existing table selection state
  const [selectedTable, setSelectedTable] = useState("");

  // Common state
  const [mode, setMode] = useState<Mode>("create");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<{ table: string; rows: number } | null>(null);

  // Reset state when dialog opens
  useEffect(() => {
    if (open) {
      setError(null);
      setSuccess(null);
    }
  }, [open]);

  // Validate individual name part
  const isValidName = (name: string): boolean => {
    return name === "" || NAME_PATTERN.test(name);
  };

  // Build full table identifier for create mode
  const getTargetTable = (): string => {
    if (mode === "create") {
      return `${domain}.${database}.${tableName}`;
    }
    return selectedTable;
  };

  // Check if form is valid
  const isFormValid = (): boolean => {
    if (!result) return false;

    if (mode === "create") {
      return (
        domain.length > 0 &&
        database.length > 0 &&
        tableName.length > 0 &&
        isValidName(domain) &&
        isValidName(database) &&
        isValidName(tableName)
      );
    }
    return selectedTable.length > 0;
  };

  async function handleSubmit() {
    if (!isFormValid()) return;

    setLoading(true);
    setError(null);
    setSuccess(null);

    const targetTable = getTargetTable();

    // Build partition_by for create/replace modes
    const partition_by =
      (mode === "create" || mode === "replace") && partitionFields.length > 0
        ? partitionFields.map((pf) => ({
            source_column: pf.source_column,
            transform: pf.transform,
            transform_arg: pf.transform_arg,
          }))
        : undefined;

    try {
      const response = await createTableFromQuery({
        sql,
        target_table: targetTable,
        mode,
        partition_by,
      });

      if (response.error) {
        // Parse error - FastAPI returns {"detail": "message"} format
        try {
          const parsed = JSON.parse(response.error);
          setError(parsed.detail || response.error);
        } catch {
          setError(response.error);
        }
      } else if (response.data) {
        setSuccess({
          table: response.data.table,
          rows: response.data.rows_written,
        });
        onSuccess?.(response.data.table, response.data.rows_written);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }

  function handleClose() {
    if (!loading) {
      onOpenChange(false);
      // Reset form after a delay
      setTimeout(() => {
        setDomain("");
        setDatabase("");
        setTableName("");
        setPartitionFields([]);
        setSelectedTable("");
        setMode("create");
        setError(null);
        setSuccess(null);
      }, 200);
    }
  }

  return (
    <Dialog open={open} onOpenChange={handleClose}>
      <DialogContent className="sm:max-w-[600px]">
        <DialogHeader>
          <DialogTitle>Create Table from Query Results</DialogTitle>
          <DialogDescription>
            Save the query results to an Iceberg table
          </DialogDescription>
        </DialogHeader>

        {/* Success message */}
        {success && (
          <Alert className="border-green-200 bg-green-50 dark:border-green-800 dark:bg-green-950">
            <CheckCircle2 className="h-4 w-4 text-green-600 dark:text-green-400" />
            <AlertDescription className="text-green-700 dark:text-green-300">
              Successfully wrote {success.rows.toLocaleString()} rows to{" "}
              <span className="font-mono">{success.table}</span>
            </AlertDescription>
          </Alert>
        )}

        {/* Error message */}
        {error && (
          <Alert variant="destructive">
            <AlertCircle className="h-4 w-4" />
            <AlertDescription className="text-xs">{error}</AlertDescription>
          </Alert>
        )}

        {/* Schema preview */}
        {result && (
          <div className="space-y-2">
            <Label className="text-sm font-medium">Schema Preview</Label>
            <div className="flex flex-wrap gap-1.5 p-3 rounded-md border bg-muted/30 max-h-24 overflow-y-auto">
              {result.schema.map((col) => (
                <Badge key={col.name} variant="secondary" className="text-xs font-mono">
                  {col.name}
                  <span className="ml-1 text-muted-foreground">({col.type})</span>
                </Badge>
              ))}
            </div>
            <p className="text-xs text-muted-foreground">
              {result.row_count.toLocaleString()} rows will be written
            </p>
          </div>
        )}

        {/* Mode tabs */}
        <Tabs value={mode} onValueChange={(v) => setMode(v as Mode)}>
          <TabsList className="grid w-full grid-cols-3">
            <TabsTrigger value="create" className="gap-1.5">
              <Plus className="h-3.5 w-3.5" />
              Create New
            </TabsTrigger>
            <TabsTrigger value="replace" className="gap-1.5">
              <Replace className="h-3.5 w-3.5" />
              Replace
            </TabsTrigger>
            <TabsTrigger value="append" className="gap-1.5">
              <ListPlus className="h-3.5 w-3.5" />
              Append
            </TabsTrigger>
          </TabsList>

          {/* Create New Tab */}
          <TabsContent value="create" className="space-y-4 mt-4">
            <div className="grid grid-cols-3 gap-3">
              <div className="space-y-2">
                <Label htmlFor="domain">Domain</Label>
                <Input
                  id="domain"
                  placeholder="e.g., analytics"
                  value={domain}
                  onChange={(e) => setDomain(e.target.value.toLowerCase().trim())}
                  className={!isValidName(domain) ? "border-destructive" : ""}
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="database">Database</Label>
                <Input
                  id="database"
                  placeholder="e.g., bronze"
                  value={database}
                  onChange={(e) => setDatabase(e.target.value.toLowerCase().trim())}
                  className={!isValidName(database) ? "border-destructive" : ""}
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="tableName">Table</Label>
                <Input
                  id="tableName"
                  placeholder="e.g., query_results"
                  value={tableName}
                  onChange={(e) => setTableName(e.target.value.toLowerCase().trim())}
                  className={!isValidName(tableName) ? "border-destructive" : ""}
                />
              </div>
            </div>
            <p className="text-xs text-muted-foreground">
              Names must be lowercase, start with a letter, and contain only letters, numbers, and underscores.
            </p>
            {domain && database && tableName && (
              <p className="text-sm">
                Table identifier:{" "}
                <span className="font-mono font-medium">{`${domain}.${database}.${tableName}`}</span>
              </p>
            )}

            {/* Partition Configuration */}
            {result && (
              <PartitionConfigPanel
                columns={result.schema}
                partitionFields={partitionFields}
                onChange={setPartitionFields}
                disabled={loading}
              />
            )}
          </TabsContent>

          {/* Replace Tab */}
          <TabsContent value="replace" className="space-y-4 mt-4">
            <div className="space-y-2">
              <Label>Select Table to Replace</Label>
              <TableSelector
                value={selectedTable}
                onChange={setSelectedTable}
                placeholder="Select a table to replace..."
              />
            </div>
            <Alert>
              <AlertCircle className="h-4 w-4" />
              <AlertDescription className="text-xs">
                This will delete all existing data in the selected table and replace it with the query results.
              </AlertDescription>
            </Alert>

            {/* Partition Configuration for Replace mode */}
            {result && (
              <PartitionConfigPanel
                columns={result.schema}
                partitionFields={partitionFields}
                onChange={setPartitionFields}
                disabled={loading}
              />
            )}
          </TabsContent>

          {/* Append Tab */}
          <TabsContent value="append" className="space-y-4 mt-4">
            <div className="space-y-2">
              <Label>Select Table to Append To</Label>
              <TableSelector
                value={selectedTable}
                onChange={setSelectedTable}
                placeholder="Select a table to append to..."
              />
            </div>
            <p className="text-xs text-muted-foreground">
              Query results will be added to the existing table. Schema must be compatible.
            </p>
          </TabsContent>
        </Tabs>

        {/* Actions */}
        <div className="flex justify-end gap-2 pt-4">
          <Button variant="outline" onClick={handleClose} disabled={loading}>
            {success ? "Close" : "Cancel"}
          </Button>
          {!success && (
            <Button onClick={handleSubmit} disabled={!isFormValid() || loading}>
              {loading ? (
                <>
                  <Loader2 className="h-4 w-4 mr-1 animate-spin" />
                  Creating...
                </>
              ) : (
                <>
                  {mode === "create" && <Plus className="h-4 w-4 mr-1" />}
                  {mode === "replace" && <Replace className="h-4 w-4 mr-1" />}
                  {mode === "append" && <ListPlus className="h-4 w-4 mr-1" />}
                  {mode === "create" && "Create Table"}
                  {mode === "replace" && "Replace Table"}
                  {mode === "append" && "Append to Table"}
                </>
              )}
            </Button>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
