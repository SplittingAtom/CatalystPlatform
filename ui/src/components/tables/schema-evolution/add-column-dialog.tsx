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
import { Switch } from "@/components/ui/switch";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Loader2, AlertCircle, Plus } from "lucide-react";
import { addColumn } from "@/lib/api";
import {
  ICEBERG_DATA_TYPES,
  isValidColumnName,
  type ColumnDefinition,
} from "@/types/tables";

interface AddColumnDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  namespace: string;
  tableName: string;
  existingColumns: ColumnDefinition[];
  onSuccess: (newSchema: ColumnDefinition[]) => void;
}

export function AddColumnDialog({
  open,
  onOpenChange,
  namespace,
  tableName,
  existingColumns,
  onSuccess,
}: AddColumnDialogProps) {
  const [name, setName] = useState("");
  const [dataType, setDataType] = useState<string>("string");
  const [nullable, setNullable] = useState(true);
  const [doc, setDoc] = useState("");
  const [afterColumn, setAfterColumn] = useState<string>("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Reset form when dialog opens
  useEffect(() => {
    if (open) {
      setName("");
      setDataType("string");
      setNullable(true);
      setDoc("");
      setAfterColumn("");
      setError(null);
    }
  }, [open]);

  const nameError = name && !isValidColumnName(name)
    ? "Must be lowercase, start with letter, contain only letters, numbers, underscores"
    : null;

  const duplicateError = name && existingColumns.some(c => c.name === name)
    ? `Column "${name}" already exists`
    : null;

  const isValid = name && !nameError && !duplicateError && dataType;

  async function handleSubmit() {
    if (!isValid) return;

    setLoading(true);
    setError(null);

    const result = await addColumn(namespace, tableName, {
      name,
      data_type: dataType,
      nullable,
      doc: doc || undefined,
      after: afterColumn || undefined,
    });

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
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[425px]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Plus className="h-5 w-5" />
            Add Column
          </DialogTitle>
          <DialogDescription>
            Add a new column to{" "}
            <code className="font-mono text-xs bg-muted px-1 py-0.5 rounded">
              {namespace}.{tableName}
            </code>
          </DialogDescription>
        </DialogHeader>

        <div className="grid gap-4 py-4">
          {/* Column Name */}
          <div className="grid gap-2">
            <Label htmlFor="name">Column Name</Label>
            <Input
              id="name"
              value={name}
              onChange={(e) => setName(e.target.value.toLowerCase())}
              placeholder="new_column"
              className={nameError || duplicateError ? "border-destructive" : ""}
            />
            {(nameError || duplicateError) && (
              <p className="text-sm text-destructive">
                {nameError || duplicateError}
              </p>
            )}
          </div>

          {/* Data Type */}
          <div className="grid gap-2">
            <Label htmlFor="data_type">Data Type</Label>
            <Select value={dataType} onValueChange={setDataType}>
              <SelectTrigger>
                <SelectValue placeholder="Select type" />
              </SelectTrigger>
              <SelectContent>
                {ICEBERG_DATA_TYPES.map((type) => (
                  <SelectItem key={type} value={type}>
                    {type}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          {/* Nullable */}
          <div className="flex items-center justify-between">
            <div className="space-y-0.5">
              <Label htmlFor="nullable">Nullable</Label>
              <p className="text-sm text-muted-foreground">
                Allow NULL values in this column
              </p>
            </div>
            <Switch
              id="nullable"
              checked={nullable}
              onCheckedChange={setNullable}
            />
          </div>

          {/* Position (after column) */}
          <div className="grid gap-2">
            <Label htmlFor="after">Position</Label>
            <Select value={afterColumn || "__end__"} onValueChange={(v) => setAfterColumn(v === "__end__" ? "" : v)}>
              <SelectTrigger>
                <SelectValue placeholder="Add at end (default)" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="__end__">Add at end</SelectItem>
                {existingColumns.map((col) => (
                  <SelectItem key={col.field_id} value={col.name}>
                    After &quot;{col.name}&quot;
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          {/* Documentation */}
          <div className="grid gap-2">
            <Label htmlFor="doc">Documentation (optional)</Label>
            <Textarea
              id="doc"
              value={doc}
              onChange={(e) => setDoc(e.target.value)}
              placeholder="Description of this column..."
              className="resize-none"
              rows={2}
            />
          </div>

          {error && (
            <Alert variant="destructive">
              <AlertCircle className="h-4 w-4" />
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={handleSubmit} disabled={!isValid || loading}>
            {loading && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            Add Column
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
