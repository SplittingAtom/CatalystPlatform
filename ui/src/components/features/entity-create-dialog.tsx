"use client";

/**
 * Entity Create Dialog
 * Creates a feature-store Entity: a named, ordered set of join-key columns.
 * Composite (2+ column) keys are first-class — rows can be reordered.
 */

import { useState, useEffect, useRef } from "react";
import {
  AlertCircle,
  ArrowDown,
  ArrowUp,
  KeyRound,
  Loader2,
  Plus,
  Table2,
  X,
} from "lucide-react";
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
import { Textarea } from "@/components/ui/textarea";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Checkbox } from "@/components/ui/checkbox";
import { toast } from "sonner";
import { CatalogPickerPopover } from "@/components/shared/catalog-picker-popover";
import { getFullTableInfo } from "@/lib/api";
import { createFeatureEntity, parseFeatureApiError } from "@/lib/api/features";
import { FEATURE_NAME_PATTERN } from "@/types/features";

interface SourceColumn {
  name: string;
  type: string;
}

interface EntityCreateDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Called with the created entity's name (callers may ignore it). */
  onSuccess?: (entityName: string) => void;
}

export function EntityCreateDialog({ open, onOpenChange, onSuccess }: EntityCreateDialogProps) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [keyColumns, setKeyColumns] = useState<string[]>([""]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Table-sourced key-column picker
  const [sourceTable, setSourceTable] = useState<string | null>(null);
  const [sourceColumns, setSourceColumns] = useState<SourceColumn[] | null>(null);
  const [schemaLoading, setSchemaLoading] = useState(false);
  const [schemaError, setSchemaError] = useState<string | null>(null);
  const schemaRequestRef = useRef(0);

  // Reset state when dialog opens
  useEffect(() => {
    if (open) {
      setName("");
      setDescription("");
      setKeyColumns([""]);
      setError(null);
      setLoading(false);
      setSourceTable(null);
      setSourceColumns(null);
      setSchemaLoading(false);
      setSchemaError(null);
      schemaRequestRef.current += 1;
    }
  }, [open]);

  // Pure validation predicates
  const isValidName = (value: string): boolean =>
    value === "" || FEATURE_NAME_PATTERN.test(value);

  const trimmedKeys = keyColumns.map((k) => k.trim()).filter((k) => k.length > 0);
  const hasDuplicateKeys = new Set(trimmedKeys).size !== trimmedKeys.length;
  const allKeysValid = trimmedKeys.every((k) => FEATURE_NAME_PATTERN.test(k));

  const isFormValid = (): boolean =>
    name.length > 0 &&
    FEATURE_NAME_PATTERN.test(name) &&
    trimmedKeys.length >= 1 &&
    allKeysValid &&
    !hasDuplicateKeys;

  function handleKeyColumnChange(index: number, value: string) {
    setKeyColumns((prev) =>
      prev.map((col, i) => (i === index ? value.toLowerCase().trim() : col))
    );
  }

  function handleAddKeyColumn() {
    setKeyColumns((prev) => [...prev, ""]);
  }

  function handleRemoveKeyColumn(index: number) {
    setKeyColumns((prev) =>
      prev.length > 1 ? prev.filter((_, i) => i !== index) : prev
    );
  }

  function handleMoveKeyColumn(index: number, direction: -1 | 1) {
    setKeyColumns((prev) => {
      const target = index + direction;
      if (target < 0 || target >= prev.length) return prev;
      const next = [...prev];
      [next[index], next[target]] = [next[target], next[index]];
      return next;
    });
  }

  async function handleTableSelect(identifier: string) {
    const parts = identifier.split(".");
    if (parts.length < 3) {
      setSchemaError(`"${identifier}" is not a catalog.namespace.table identifier.`);
      return;
    }
    const catalog = parts[0];
    const namespace = parts.slice(1, -1).join(".");
    const table = parts[parts.length - 1];

    const requestId = ++schemaRequestRef.current;
    setSourceTable(identifier);
    setSourceColumns(null);
    setSchemaError(null);
    setSchemaLoading(true);

    try {
      const result = await getFullTableInfo(catalog, namespace, table);
      if (schemaRequestRef.current !== requestId) return; // superseded by a newer pick
      if (result.error) {
        setSchemaError(result.error);
      } else if (result.data) {
        setSourceColumns(
          result.data.schema.map(({ name: colName, type }) => ({ name: colName, type }))
        );
      } else {
        setSchemaError("No schema returned for this table.");
      }
    } catch (err) {
      if (schemaRequestRef.current !== requestId) return;
      setSchemaError(err instanceof Error ? err.message : String(err));
    } finally {
      if (schemaRequestRef.current === requestId) {
        setSchemaLoading(false);
      }
    }
  }

  function handleClearSourceTable() {
    schemaRequestRef.current += 1;
    setSourceTable(null);
    setSourceColumns(null);
    setSchemaError(null);
    setSchemaLoading(false);
  }

  function handleToggleSourceColumn(columnName: string) {
    const normalized = columnName.toLowerCase();
    setKeyColumns((prev) => {
      const cleaned = prev.map((c) => c.trim()).filter((c) => c.length > 0);
      const next = cleaned.includes(normalized)
        ? cleaned.filter((c) => c !== normalized)
        : [...cleaned, normalized];
      return next.length > 0 ? next : [""];
    });
  }

  async function handleSubmit() {
    if (!isFormValid()) return;

    setLoading(true);
    setError(null);

    try {
      const response = await createFeatureEntity({
        name,
        description: description.trim() || undefined,
        key_columns: trimmedKeys,
      });

      if (response.error) {
        setError(parseFeatureApiError(response.error).join("\n"));
      } else {
        toast.success(`Entity "${name}" created`);
        onSuccess?.(name);
        onOpenChange(false);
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
    }
  }

  return (
    <Dialog open={open} onOpenChange={handleClose}>
      <DialogContent className="sm:max-w-[520px]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <KeyRound className="h-4 w-4" />
            New Entity
          </DialogTitle>
          <DialogDescription>
            An entity is a named join key. Feature views reference it to declare
            how their table joins to your training data.
          </DialogDescription>
        </DialogHeader>

        {error && (
          <Alert variant="destructive">
            <AlertCircle className="h-4 w-4" />
            <AlertDescription className="text-xs whitespace-pre-line">{error}</AlertDescription>
          </Alert>
        )}

        <div className="space-y-4">
          <div className="space-y-2">
            <Label htmlFor="entity-name">Name</Label>
            <Input
              id="entity-name"
              placeholder="e.g., driver"
              value={name}
              onChange={(e) => setName(e.target.value.toLowerCase().trim())}
              className={!isValidName(name) ? "border-destructive" : ""}
            />
            <p className="text-xs text-muted-foreground">
              Lowercase, starts with a letter; letters, numbers, and underscores only.
            </p>
          </div>

          <div className="space-y-2">
            <Label htmlFor="entity-description">Description (optional)</Label>
            <Textarea
              id="entity-description"
              placeholder="What does this entity identify?"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              rows={2}
            />
          </div>

          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <Label>Key Columns (ordered)</Label>
              <CatalogPickerPopover
                onSelect={handleTableSelect}
                includeViews={false}
                placeholder="Select from table..."
              />
            </div>
            {sourceTable && (
              <div className="rounded-md border">
                <div className="flex items-center justify-between gap-2 px-2 py-1.5 border-b bg-muted/50">
                  <div className="flex items-center gap-1.5 min-w-0">
                    <Table2 className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                    <span className="font-mono text-xs truncate">{sourceTable}</span>
                  </div>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    className="h-6 w-6 shrink-0 text-muted-foreground hover:text-foreground"
                    onClick={handleClearSourceTable}
                    aria-label="Clear selected table"
                  >
                    <X className="h-3.5 w-3.5" />
                  </Button>
                </div>
                {schemaLoading && (
                  <div className="flex items-center justify-center py-3 text-xs text-muted-foreground">
                    <Loader2 className="h-3.5 w-3.5 mr-2 animate-spin" />
                    Loading schema...
                  </div>
                )}
                {schemaError && (
                  <p className="px-2 py-2 text-xs text-destructive">
                    Failed to load schema: {schemaError}
                  </p>
                )}
                {!schemaLoading && !schemaError && sourceColumns && (
                  <div className="max-h-44 overflow-y-auto p-1.5 space-y-0.5">
                    {sourceColumns.map((col) => {
                      const checked = trimmedKeys.includes(col.name.toLowerCase());
                      return (
                        <div key={col.name} className="flex items-center gap-2 px-1 py-0.5">
                          <Checkbox
                            id={`entity-key-col-${col.name}`}
                            checked={checked}
                            onCheckedChange={() => handleToggleSourceColumn(col.name)}
                            disabled={loading}
                          />
                          <label
                            htmlFor={`entity-key-col-${col.name}`}
                            className="flex items-center gap-1.5 cursor-pointer min-w-0"
                          >
                            <span className="font-mono text-sm truncate">{col.name}</span>
                            <span className="text-xs text-muted-foreground">({col.type})</span>
                          </label>
                        </div>
                      );
                    })}
                    {sourceColumns.length === 0 && (
                      <p className="text-xs text-muted-foreground text-center py-2">
                        This table has no columns.
                      </p>
                    )}
                  </div>
                )}
              </div>
            )}
            <div className="space-y-1.5">
              {keyColumns.map((col, index) => (
                <div key={index} className="flex items-center gap-1.5">
                  <span className="w-5 text-xs text-muted-foreground font-mono text-right shrink-0">
                    {index + 1}.
                  </span>
                  <Input
                    placeholder="e.g., driver_id"
                    value={col}
                    onChange={(e) => handleKeyColumnChange(index, e.target.value)}
                    className={`h-8 font-mono text-sm ${!isValidName(col) ? "border-destructive" : ""}`}
                  />
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    className="h-8 w-8 shrink-0 text-muted-foreground hover:text-foreground"
                    onClick={() => handleMoveKeyColumn(index, -1)}
                    disabled={index === 0 || loading}
                    aria-label="Move key column up"
                  >
                    <ArrowUp className="h-3.5 w-3.5" />
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    className="h-8 w-8 shrink-0 text-muted-foreground hover:text-foreground"
                    onClick={() => handleMoveKeyColumn(index, 1)}
                    disabled={index === keyColumns.length - 1 || loading}
                    aria-label="Move key column down"
                  >
                    <ArrowDown className="h-3.5 w-3.5" />
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    className="h-8 w-8 shrink-0 text-muted-foreground hover:text-destructive"
                    onClick={() => handleRemoveKeyColumn(index)}
                    disabled={keyColumns.length <= 1 || loading}
                    aria-label="Remove key column"
                  >
                    <X className="h-3.5 w-3.5" />
                  </Button>
                </div>
              ))}
            </div>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={handleAddKeyColumn}
              disabled={loading}
            >
              <Plus className="h-4 w-4 mr-1" />
              Add Key Column
            </Button>
            {hasDuplicateKeys && (
              <p className="text-xs text-destructive">Key columns must be unique.</p>
            )}
            <p className="text-xs text-muted-foreground">
              Order matters for composite keys. Browse a table to check off its
              columns, or type names manually. Column names are validated against
              each table when a feature view is registered.
            </p>
          </div>
        </div>

        <div className="flex justify-end gap-2 pt-4">
          <Button variant="outline" onClick={handleClose} disabled={loading}>
            Cancel
          </Button>
          <Button onClick={handleSubmit} disabled={!isFormValid() || loading}>
            {loading ? (
              <>
                <Loader2 className="h-4 w-4 mr-1 animate-spin" />
                Creating...
              </>
            ) : (
              <>
                <Plus className="h-4 w-4 mr-1" />
                Create Entity
              </>
            )}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
