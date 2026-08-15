"use client";

/**
 * Register-view-for-entity flow.
 * Launched from an entity's detail panel: pick a source table (candidate
 * tables that already share the entity's key columns, or any table via the
 * catalog browser), load its schema, then hand off to the standard
 * RegisterFeatureViewDialog with the entity preselected.
 */

import { useState, useEffect, useRef } from "react";
import { AlertCircle, Loader2, Table2 } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { CatalogPickerPopover } from "@/components/shared/catalog-picker-popover";
import { getFullTableInfo } from "@/lib/api";
import { RegisterFeatureViewDialog } from "./register-feature-view-dialog";

interface SchemaColumn {
  name: string;
  type: string;
}

interface RegisterViewForEntityDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  entityName: string;
  /** Full "catalog.namespace.table" identifiers sharing the entity's keys. */
  candidateTables: string[];
  /** Skips the chooser and loads this table directly (candidate badge click). */
  initialTable?: string | null;
  onSuccess?: () => void;
}

export function RegisterViewForEntityDialog({
  open,
  onOpenChange,
  entityName,
  candidateTables,
  initialTable,
  onSuccess,
}: RegisterViewForEntityDialogProps) {
  const [tablePath, setTablePath] = useState<string | null>(null);
  const [columns, setColumns] = useState<SchemaColumn[] | null>(null);
  const [schemaLoading, setSchemaLoading] = useState(false);
  const [schemaError, setSchemaError] = useState<string | null>(null);
  const schemaRequestRef = useRef(0);

  useEffect(() => {
    if (!open) return;
    setTablePath(null);
    setColumns(null);
    setSchemaError(null);
    setSchemaLoading(false);
    schemaRequestRef.current += 1;
    if (initialTable) {
      loadSchema(initialTable);
    }
  }, [open, initialTable]);

  async function loadSchema(identifier: string) {
    const parts = identifier.split(".");
    if (parts.length < 3) {
      setSchemaError(`"${identifier}" is not a catalog.namespace.table identifier.`);
      return;
    }
    const catalog = parts[0];
    const namespace = parts.slice(1, -1).join(".");
    const table = parts[parts.length - 1];

    const requestId = ++schemaRequestRef.current;
    setTablePath(identifier);
    setColumns(null);
    setSchemaError(null);
    setSchemaLoading(true);

    try {
      const result = await getFullTableInfo(catalog, namespace, table);
      if (schemaRequestRef.current !== requestId) return; // superseded
      if (result.error) {
        setSchemaError(result.error);
        setTablePath(null);
      } else if (result.data) {
        setColumns(
          result.data.schema.map(({ name, type }) => ({ name, type }))
        );
      } else {
        setSchemaError("No schema returned for this table.");
        setTablePath(null);
      }
    } catch (err) {
      if (schemaRequestRef.current !== requestId) return;
      setSchemaError(err instanceof Error ? err.message : String(err));
      setTablePath(null);
    } finally {
      if (schemaRequestRef.current === requestId) {
        setSchemaLoading(false);
      }
    }
  }

  // Schema loaded: hand off to the standard register dialog.
  if (open && tablePath && columns) {
    return (
      <RegisterFeatureViewDialog
        open={open}
        onOpenChange={onOpenChange}
        tablePath={tablePath}
        columns={columns}
        defaultEntity={entityName}
        onSuccess={onSuccess}
      />
    );
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[520px]">
        <DialogHeader>
          <DialogTitle>Register Feature View</DialogTitle>
          <DialogDescription>
            Pick the source table for a new{" "}
            <span className="font-mono">{entityName}</span> feature view. The
            table is not copied or modified.
          </DialogDescription>
        </DialogHeader>

        {schemaError && (
          <Alert variant="destructive">
            <AlertCircle className="h-4 w-4" />
            <AlertDescription className="text-xs">
              Failed to load schema: {schemaError}
            </AlertDescription>
          </Alert>
        )}

        {schemaLoading ? (
          <div className="flex items-center justify-center py-8 text-sm text-muted-foreground">
            <Loader2 className="h-4 w-4 mr-2 animate-spin" />
            Loading schema for <span className="font-mono ml-1">{tablePath}</span>…
          </div>
        ) : (
          <div className="space-y-4">
            {candidateTables.length > 0 && (
              <div className="space-y-2">
                <p className="text-sm font-medium">
                  Candidate tables ({candidateTables.length})
                </p>
                <p className="text-xs text-muted-foreground">
                  These tables already contain every key column of this entity.
                </p>
                <div className="border rounded-md max-h-56 overflow-y-auto p-1">
                  {candidateTables.map((table) => (
                    <button
                      key={table}
                      type="button"
                      onClick={() => loadSchema(table)}
                      className="w-full flex items-center gap-2 px-2 py-1.5 rounded text-sm text-left hover:bg-muted font-mono"
                    >
                      <Table2 className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                      <span className="truncate">{table}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}

            <div className="flex items-center gap-2">
              <p className="text-xs text-muted-foreground">
                {candidateTables.length > 0
                  ? "Or browse the catalog for any other table:"
                  : "Browse the catalog for a source table:"}
              </p>
              <CatalogPickerPopover
                onSelect={loadSchema}
                includeViews={false}
                placeholder="Browse catalog..."
              />
            </div>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
