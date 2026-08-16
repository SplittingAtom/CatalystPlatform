"use client";

/**
 * Register Feature View Dialog
 * Annotates an existing Iceberg table as a feature view: entity join key,
 * event-time column, feature columns, and an optional TTL. The table itself
 * is untouched — the datalake stays the single copy of the data.
 */

import { useState, useEffect } from "react";
import { AlertCircle, AlertTriangle, KeyRound, Loader2, Plus } from "lucide-react";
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
import { Badge } from "@/components/ui/badge";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { toast } from "sonner";
import {
  createFeatureView,
  listFeatureEntities,
  parseFeatureApiError,
} from "@/lib/api/features";
import { FEATURE_NAME_PATTERN } from "@/types/features";
import type { Entity, ValidationWarning } from "@/types/features";
import { EntityCreateDialog } from "./entity-create-dialog";

interface SchemaColumn {
  name: string;
  type: string;
}

interface RegisterFeatureViewDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Full "catalog.namespace.table" identifier. */
  tablePath: string;
  columns: SchemaColumn[];
  /** Preselects the entity (e.g. when launched from an entity detail panel). */
  defaultEntity?: string;
  /** Called with the created view's name (callers may ignore it). */
  onSuccess?: (viewName: string) => void;
}

const TEMPORAL_TYPES = ["timestamp", "timestamptz", "date"];

function isTemporalType(type: string): boolean {
  const lower = type.toLowerCase();
  return TEMPORAL_TYPES.some((t) => lower.includes(t));
}

export function RegisterFeatureViewDialog({
  open,
  onOpenChange,
  tablePath,
  columns,
  defaultEntity,
  onSuccess,
}: RegisterFeatureViewDialogProps) {
  const [name, setName] = useState("");
  const [entityName, setEntityName] = useState("");
  const [eventTimeColumn, setEventTimeColumn] = useState("");
  const [selectedColumns, setSelectedColumns] = useState<string[]>([]);
  const [columnDescriptions, setColumnDescriptions] = useState<Record<string, string>>({});
  const [ttlDays, setTtlDays] = useState("");
  const [description, setDescription] = useState("");

  const [entities, setEntities] = useState<Entity[]>([]);
  const [entitiesError, setEntitiesError] = useState<string | null>(null);
  const [entityDialogOpen, setEntityDialogOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [errors, setErrors] = useState<string[]>([]);
  const [warnings, setWarnings] = useState<ValidationWarning[] | null>(null);

  // Reset state and fetch entities when dialog opens
  useEffect(() => {
    if (!open) return;
    setName("");
    setEntityName(defaultEntity ?? "");
    setEventTimeColumn("");
    setSelectedColumns([]);
    setColumnDescriptions({});
    setTtlDays("");
    setDescription("");
    setErrors([]);
    setWarnings(null);
    setEntitiesError(null);
    setLoading(false);

    listFeatureEntities().then((result) => {
      if (result.error) {
        setEntitiesError(parseFeatureApiError(result.error).join("; "));
      } else if (result.data) {
        setEntities(result.data.entities);
      }
    });
  }, [open, defaultEntity]);

  // Derived table reference: namespace is the dotted catalog-qualified prefix
  const pathParts = tablePath.split(".");
  const tableRef = {
    namespace: pathParts.slice(0, -1).join("."),
    name: pathParts[pathParts.length - 1],
  };

  const selectedEntity = entities.find((e) => e.name === entityName) ?? null;
  const missingKeyColumns = selectedEntity
    ? selectedEntity.key_columns.filter((k) => !columns.some((c) => c.name === k))
    : [];

  const temporalColumns = columns.filter((c) => isTemporalType(c.type));
  const otherColumns = columns.filter((c) => !isTemporalType(c.type));
  const eventTimeIsTemporal =
    eventTimeColumn === "" || isTemporalType(columns.find((c) => c.name === eventTimeColumn)?.type ?? "");

  const featureCandidates = columns.filter((c) => c.name !== eventTimeColumn);

  const isValidName = (value: string): boolean =>
    value === "" || FEATURE_NAME_PATTERN.test(value);

  const ttlDaysParsed = ttlDays === "" ? undefined : parseInt(ttlDays, 10);
  const ttlValid = ttlDaysParsed === undefined || (!isNaN(ttlDaysParsed) && ttlDaysParsed > 0);

  const isFormValid = (): boolean =>
    name.length > 0 &&
    FEATURE_NAME_PATTERN.test(name) &&
    entityName.length > 0 &&
    eventTimeColumn.length > 0 &&
    selectedColumns.length >= 1 &&
    ttlValid;

  function handleEventTimeChange(value: string) {
    setEventTimeColumn(value);
    // The event-time column cannot also be a feature column
    setSelectedColumns((prev) => prev.filter((c) => c !== value));
  }

  function toggleColumn(columnName: string) {
    setSelectedColumns((prev) =>
      prev.includes(columnName)
        ? prev.filter((c) => c !== columnName)
        : [...prev, columnName]
    );
  }

  function handleColumnDescriptionChange(columnName: string, value: string) {
    setColumnDescriptions((prev) => ({ ...prev, [columnName]: value }));
  }

  async function handleSubmit() {
    if (!isFormValid()) return;

    setLoading(true);
    setErrors([]);
    setWarnings(null);

    try {
      const response = await createFeatureView({
        name,
        entity: entityName,
        table: tableRef,
        event_time_column: eventTimeColumn,
        feature_columns: selectedColumns.map((col) => ({
          name: col,
          description: columnDescriptions[col]?.trim() || undefined,
        })),
        ttl_days: ttlDaysParsed,
        description: description.trim() || undefined,
      });

      if (response.error) {
        setErrors(parseFeatureApiError(response.error));
      } else if (response.data) {
        toast.success(`Feature view "${name}" registered`);
        onSuccess?.(name);
        if (response.data.warnings.length > 0) {
          // Keep the dialog open so the user sees the warnings
          setWarnings(response.data.warnings);
        } else {
          onOpenChange(false);
        }
      }
    } catch (err) {
      setErrors([err instanceof Error ? err.message : String(err)]);
    } finally {
      setLoading(false);
    }
  }

  function handleClose() {
    if (!loading) {
      onOpenChange(false);
    }
  }

  const registered = warnings !== null;

  return (
    <Dialog open={open} onOpenChange={handleClose}>
      <DialogContent className="sm:max-w-[640px] max-h-[85vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Register as Feature View</DialogTitle>
          <DialogDescription>
            Annotate <span className="font-mono">{tablePath}</span> as a feature view.
            The table is not copied or modified.
          </DialogDescription>
        </DialogHeader>

        {errors.length > 0 && (
          <Alert variant="destructive">
            <AlertCircle className="h-4 w-4" />
            <AlertDescription className="text-xs">
              <ul className="list-disc list-inside space-y-0.5">
                {errors.map((e, i) => (
                  <li key={i}>{e}</li>
                ))}
              </ul>
            </AlertDescription>
          </Alert>
        )}

        {registered && (
          <Alert className="border-amber-300 bg-amber-50 dark:border-amber-800 dark:bg-amber-950">
            <AlertTriangle className="h-4 w-4 text-amber-600 dark:text-amber-400" />
            <AlertDescription className="text-xs text-amber-700 dark:text-amber-300">
              <p className="font-medium mb-1">Registered with warnings:</p>
              <ul className="list-disc list-inside space-y-0.5">
                {warnings.map((w, i) => (
                  <li key={i}>{w.message}</li>
                ))}
              </ul>
            </AlertDescription>
          </Alert>
        )}

        {entitiesError && (
          <Alert variant="destructive">
            <AlertCircle className="h-4 w-4" />
            <AlertDescription className="text-xs">
              Failed to load entities: {entitiesError}
            </AlertDescription>
          </Alert>
        )}

        {!registered && (
          <div className="space-y-4">
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-2">
                <Label htmlFor="fv-name">View Name</Label>
                <Input
                  id="fv-name"
                  placeholder="e.g., driver_hourly_stats"
                  value={name}
                  onChange={(e) => setName(e.target.value.toLowerCase().trim())}
                  className={!isValidName(name) ? "border-destructive" : ""}
                />
              </div>
              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <Label>Entity</Label>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="h-6 px-2 text-xs"
                    onClick={() => setEntityDialogOpen(true)}
                  >
                    <Plus className="h-3 w-3 mr-1" />
                    New entity
                  </Button>
                </div>
                <Select value={entityName} onValueChange={setEntityName}>
                  <SelectTrigger>
                    <SelectValue
                      placeholder={entities.length === 0 ? "No entities yet" : "Select entity"}
                    />
                  </SelectTrigger>
                  <SelectContent>
                    {entities.map((entity) => (
                      <SelectItem key={entity.id} value={entity.name}>
                        <span className="font-mono text-sm">{entity.name}</span>
                        <span className="ml-2 text-xs text-muted-foreground">
                          ({entity.key_columns.join(", ")})
                        </span>
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            </div>

            {entities.length === 0 && !entitiesError && (
              <p className="text-xs text-muted-foreground">
                No entities exist yet — use <span className="font-medium">New entity</span>{" "}
                above to create one. An entity names the join key this view is
                keyed by.
              </p>
            )}

            {selectedEntity && (
              <div className="flex flex-wrap items-center gap-1.5 text-xs">
                <KeyRound className="h-3.5 w-3.5 text-muted-foreground" />
                <span className="text-muted-foreground">Key columns:</span>
                {selectedEntity.key_columns.map((k) => (
                  <Badge
                    key={k}
                    variant={missingKeyColumns.includes(k) ? "destructive" : "secondary"}
                    className="text-xs font-mono"
                  >
                    {k}
                  </Badge>
                ))}
              </div>
            )}

            {missingKeyColumns.length > 0 && (
              <p className="text-xs text-amber-600 dark:text-amber-400">
                This table&apos;s schema is missing key column
                {missingKeyColumns.length > 1 ? "s" : ""}:{" "}
                <span className="font-mono">{missingKeyColumns.join(", ")}</span>. The
                backend will validate on registration.
              </p>
            )}

            <div className="space-y-2">
              <Label>Event-Time Column</Label>
              <Select value={eventTimeColumn} onValueChange={handleEventTimeChange}>
                <SelectTrigger>
                  <SelectValue placeholder="Select event-time column" />
                </SelectTrigger>
                <SelectContent>
                  {temporalColumns.length > 0 && (
                    <SelectGroup>
                      <SelectLabel className="text-xs">Timestamp / Date</SelectLabel>
                      {temporalColumns.map((col) => (
                        <SelectItem key={col.name} value={col.name}>
                          <span className="font-mono text-sm">{col.name}</span>
                          <span className="ml-2 text-xs text-muted-foreground">({col.type})</span>
                        </SelectItem>
                      ))}
                    </SelectGroup>
                  )}
                  {otherColumns.length > 0 && (
                    <SelectGroup>
                      <SelectLabel className="text-xs">Other Types</SelectLabel>
                      {otherColumns.map((col) => (
                        <SelectItem key={col.name} value={col.name}>
                          <span className="font-mono text-sm">{col.name}</span>
                          <span className="ml-2 text-xs text-muted-foreground">({col.type})</span>
                        </SelectItem>
                      ))}
                    </SelectGroup>
                  )}
                </SelectContent>
              </Select>
              {!eventTimeIsTemporal && (
                <p className="text-xs text-amber-600 dark:text-amber-400">
                  <span className="font-mono">{eventTimeColumn}</span> is not a
                  timestamp or date column — freshness tracking may not work as expected.
                </p>
              )}
            </div>

            <div className="space-y-2">
              <Label>Feature Columns ({selectedColumns.length} selected)</Label>
              <div className="border rounded-md p-2 max-h-56 overflow-y-auto space-y-1">
                {featureCandidates.map((col) => {
                  const checked = selectedColumns.includes(col.name);
                  return (
                    <div key={col.name} className="flex items-center gap-2 px-1 py-0.5">
                      <Checkbox
                        id={`fv-col-${col.name}`}
                        checked={checked}
                        onCheckedChange={() => toggleColumn(col.name)}
                      />
                      <label
                        htmlFor={`fv-col-${col.name}`}
                        className="flex items-center gap-1.5 cursor-pointer min-w-0 shrink-0"
                      >
                        <span className="font-mono text-sm truncate">{col.name}</span>
                        <span className="text-xs text-muted-foreground">({col.type})</span>
                      </label>
                      {checked && (
                        <Input
                          placeholder="Description (optional)"
                          value={columnDescriptions[col.name] ?? ""}
                          onChange={(e) =>
                            handleColumnDescriptionChange(col.name, e.target.value)
                          }
                          className="h-7 text-xs flex-1"
                        />
                      )}
                    </div>
                  );
                })}
                {featureCandidates.length === 0 && (
                  <p className="text-xs text-muted-foreground text-center py-2">
                    No columns available.
                  </p>
                )}
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-2">
                <Label htmlFor="fv-ttl">TTL (days, optional)</Label>
                <Input
                  id="fv-ttl"
                  type="number"
                  min={1}
                  placeholder="e.g., 7"
                  value={ttlDays}
                  onChange={(e) => setTtlDays(e.target.value)}
                  className={!ttlValid ? "border-destructive" : ""}
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="fv-description">Description (optional)</Label>
                <Textarea
                  id="fv-description"
                  placeholder="What do these features capture?"
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  rows={1}
                />
              </div>
            </div>
          </div>
        )}

        <div className="flex justify-end gap-2 pt-4">
          <Button variant="outline" onClick={handleClose} disabled={loading}>
            {registered ? "Close" : "Cancel"}
          </Button>
          {!registered && (
            <Button onClick={handleSubmit} disabled={!isFormValid() || loading}>
              {loading ? (
                <>
                  <Loader2 className="h-4 w-4 mr-1 animate-spin" />
                  Registering...
                </>
              ) : (
                <>
                  <Plus className="h-4 w-4 mr-1" />
                  Register Feature View
                </>
              )}
            </Button>
          )}
        </div>
      </DialogContent>

      {/* Inline entity creation: on success, refresh the list and select it. */}
      <EntityCreateDialog
        open={entityDialogOpen}
        onOpenChange={setEntityDialogOpen}
        onSuccess={(createdName) => {
          listFeatureEntities().then((result) => {
            if (result.data) setEntities(result.data.entities);
            setEntityName(createdName);
          });
        }}
      />
    </Dialog>
  );
}
