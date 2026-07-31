"use client";

/**
 * Entity Create Dialog
 * Creates a feature-store Entity: a named, ordered set of join-key columns.
 * Composite (2+ column) keys are first-class — rows can be reordered.
 */

import { useState, useEffect } from "react";
import { AlertCircle, ArrowDown, ArrowUp, KeyRound, Loader2, Plus, X } from "lucide-react";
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
import { toast } from "sonner";
import { createFeatureEntity, parseFeatureApiError } from "@/lib/api/features";
import { FEATURE_NAME_PATTERN } from "@/types/features";

interface EntityCreateDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSuccess?: () => void;
}

export function EntityCreateDialog({ open, onOpenChange, onSuccess }: EntityCreateDialogProps) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [keyColumns, setKeyColumns] = useState<string[]>([""]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Reset state when dialog opens
  useEffect(() => {
    if (open) {
      setName("");
      setDescription("");
      setKeyColumns([""]);
      setError(null);
      setLoading(false);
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
        onSuccess?.();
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
            <Label>Key Columns (ordered)</Label>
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
              Order matters for composite keys. Column names are validated against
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
