/**
 * @deprecated Use InlineCreateFunctionForm instead (inline-create-function-form.tsx).
 * This modal dialog has been replaced by an inline form card in the function list.
 * Kept for reference only.
 */
"use client";

import { useState, useEffect } from "react";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Loader2, AlertCircle, CheckCircle2 } from "lucide-react";
import { createFunction, listFunctions } from "@/lib/functions-api";
import type { Function, FunctionVisibility } from "@/types/functions";

interface CreateFunctionDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onCreated: (func: Function) => void;
}

// Generate sample code with the function name
function getSampleCode(functionName: string): string {
  return `def ${functionName}(table_name: str = "baseball.mlb_historical.batting"):
    """
    Returns the schema of the specified Iceberg table.

    Args:
        table_name: Full table path (e.g., "catalog.namespace.table")

    Returns:
        A list of column definitions with name and type
    """
    # Query just one row to get the schema (faster than loading entire table)
    df = query(f"SELECT * FROM {table_name} LIMIT 1")

    # Get schema as a list of {name, type} dictionaries
    schema = [{"name": col, "type": str(dtype)} for col, dtype in df.schema.items()]

    return schema
`;
}

export function CreateFunctionDialog({
  open,
  onOpenChange,
  onCreated,
}: CreateFunctionDialogProps) {
  const [isCreating, setIsCreating] = useState(false);
  const [isCheckingName, setIsCheckingName] = useState(false);
  const [validationError, setValidationError] = useState<string | null>(null);
  const [nameAvailable, setNameAvailable] = useState<boolean | null>(null);

  // Form state
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [visibility, setVisibility] = useState<FunctionVisibility>("private");

  // Check name uniqueness with debounce
  useEffect(() => {
    if (!name) {
      setNameAvailable(null);
      setValidationError(null);
      return;
    }

    // Validate format first
    if (!/^[a-z][a-z0-9_]*$/.test(name)) {
      setNameAvailable(false);
      setValidationError(
        "Name must start with a letter and contain only lowercase letters, numbers, and underscores"
      );
      return;
    }

    // Track if this effect is still active
    let isActive = true;

    // Check for uniqueness
    const checkName = async () => {
      setIsCheckingName(true);
      setValidationError(null);

      const result = await listFunctions({ search: name, limit: 20 });

      // Bail if the effect was cleaned up (name changed during request)
      if (!isActive) return;

      if (result.error) {
        setValidationError("Failed to check name availability");
        setNameAvailable(null);
      } else if (result.data) {
        // Check for exact match (case-insensitive)
        const exists = result.data.functions.some(
          (f) => f.name.toLowerCase() === name.toLowerCase()
        );
        if (exists) {
          setNameAvailable(false);
          setValidationError("A function with this name already exists");
        } else {
          setNameAvailable(true);
          setValidationError(null);
        }
      }

      setIsCheckingName(false);
    };

    const debounceTimer = setTimeout(checkName, 300);
    return () => {
      isActive = false;
      clearTimeout(debounceTimer);
    };
  }, [name]);

  const resetForm = () => {
    setName("");
    setDescription("");
    setVisibility("private");
    setValidationError(null);
    setNameAvailable(null);
  };

  const handleCreate = async () => {
    // Validate name format
    if (!name || !/^[a-z][a-z0-9_]*$/.test(name)) {
      setValidationError(
        "Name must start with a letter and contain only lowercase letters, numbers, and underscores"
      );
      return;
    }

    // Check if name is available
    if (!nameAvailable) {
      return;
    }

    // Create the function with sample code
    setIsCreating(true);

    try {
      const code = getSampleCode(name);

      const result = await createFunction({
        name,
        description: description || undefined,
        code,
        return_type: "any",
        visibility,
        parameters: [],
      });

      if (result.error) {
        setValidationError(result.error);
      } else if (result.data) {
        resetForm();
        onOpenChange(false);
        onCreated(result.data);
      }
    } finally {
      setIsCreating(false);
    }
  };

  const handleClose = () => {
    if (!isCreating) {
      resetForm();
      onOpenChange(false);
    }
  };

  const handleNameChange = (value: string) => {
    // Only allow valid characters and convert to lowercase
    const sanitized = value.toLowerCase().replace(/[^a-z0-9_]/g, "");
    setName(sanitized);
  };

  return (
    <Dialog open={open} onOpenChange={handleClose}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>Create New Function</DialogTitle>
          <DialogDescription>
            Create a new Python function. After creation, you can edit the code
            in the editor.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4 py-4">
          {/* Name */}
          <div className="space-y-2">
            <Label htmlFor="name">Function Name</Label>
            <div className="relative">
              <Input
                id="name"
                value={name}
                onChange={(e) => handleNameChange(e.target.value)}
                placeholder="my_function"
                className="font-mono pr-8"
                autoFocus
              />
              {isCheckingName && (
                <Loader2 className="absolute right-2.5 top-2.5 h-4 w-4 animate-spin text-muted-foreground" />
              )}
              {!isCheckingName && nameAvailable === true && (
                <CheckCircle2 className="absolute right-2.5 top-2.5 h-4 w-4 text-green-500" />
              )}
              {!isCheckingName && nameAvailable === false && (
                <AlertCircle className="absolute right-2.5 top-2.5 h-4 w-4 text-destructive" />
              )}
            </div>
            {validationError ? (
              <p className="text-xs text-destructive" role="alert" aria-live="polite">
                {validationError}
              </p>
            ) : (
              <p className="text-xs text-muted-foreground">
                Lowercase letters, numbers, and underscores only. Must start
                with a letter.
              </p>
            )}
          </div>

          {/* Description */}
          <div className="space-y-2">
            <Label htmlFor="description">Description (optional)</Label>
            <Textarea
              id="description"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Describe what this function does..."
              className="resize-none h-20"
            />
          </div>

          {/* Visibility */}
          <div className="space-y-2">
            <Label>Scope</Label>
            <Select
              value={visibility}
              onValueChange={(v) => setVisibility(v as FunctionVisibility)}
            >
              <SelectTrigger>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="private">Private - Only you can see this function</SelectItem>
                <SelectItem value="public">Public - Everyone can see this function</SelectItem>
              </SelectContent>
            </Select>
          </div>
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={handleClose} disabled={isCreating}>
            Cancel
          </Button>
          <Button
            onClick={handleCreate}
            disabled={isCreating || !name || !nameAvailable || isCheckingName}
          >
            {isCreating ? (
              <Loader2 className="h-4 w-4 mr-1 animate-spin" />
            ) : null}
            Create
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
