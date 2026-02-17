"use client";

import { useState, useEffect, useRef } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Loader2, AlertCircle, CheckCircle2, X } from "lucide-react";
import { createFunction, listFunctions } from "@/lib/functions-api";
import type { Function, FunctionVisibility } from "@/types/functions";

interface InlineCreateFunctionFormProps {
  onCreated: (func: Function) => void;
  onCancel: () => void;
}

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

export function InlineCreateFunctionForm({
  onCreated,
  onCancel,
}: InlineCreateFunctionFormProps) {
  const [isCreating, setIsCreating] = useState(false);
  const [isCheckingName, setIsCheckingName] = useState(false);
  const [validationError, setValidationError] = useState<string | null>(null);
  const [nameAvailable, setNameAvailable] = useState<boolean | null>(null);

  const [name, setName] = useState("");
  const [visibility, setVisibility] = useState<FunctionVisibility>("private");
  const nameInputRef = useRef<HTMLInputElement>(null);

  // Auto-focus name field
  useEffect(() => {
    nameInputRef.current?.focus();
  }, []);

  // Check name uniqueness with debounce
  useEffect(() => {
    if (!name) {
      setNameAvailable(null);
      setValidationError(null);
      return;
    }

    if (!/^[a-z][a-z0-9_]*$/.test(name)) {
      setNameAvailable(false);
      setValidationError(
        "Must start with a letter, only lowercase letters, numbers, underscores"
      );
      return;
    }

    let isActive = true;

    const checkName = async () => {
      setIsCheckingName(true);
      setValidationError(null);

      const result = await listFunctions({ search: name, limit: 20 });

      if (!isActive) return;

      if (result.error) {
        setValidationError("Failed to check name availability");
        setNameAvailable(null);
      } else if (result.data) {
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

  const handleCreate = async () => {
    if (!name || !/^[a-z][a-z0-9_]*$/.test(name)) {
      setValidationError(
        "Must start with a letter, only lowercase letters, numbers, underscores"
      );
      return;
    }

    if (!nameAvailable) return;

    setIsCreating(true);

    try {
      const code = getSampleCode(name);

      const result = await createFunction({
        name,
        code,
        return_type: "any",
        visibility,
        parameters: [],
      });

      if (result.error) {
        setValidationError(result.error);
      } else if (result.data) {
        onCreated(result.data);
      }
    } finally {
      setIsCreating(false);
    }
  };

  const handleNameChange = (value: string) => {
    const sanitized = value.toLowerCase().replace(/[^a-z0-9_]/g, "");
    setName(sanitized);
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "Enter" && name && nameAvailable && !isCheckingName && !isCreating) {
      e.preventDefault();
      handleCreate();
    } else if (e.key === "Escape") {
      e.preventDefault();
      onCancel();
    }
  };

  return (
    <div
      className="p-3 rounded-lg border ring-2 ring-primary/20 bg-card space-y-3"
      onKeyDown={handleKeyDown}
    >
      {/* Name field */}
      <div className="space-y-1.5">
        <Label htmlFor="inline-fn-name" className="text-xs">
          Function Name
        </Label>
        <div className="relative">
          <Input
            ref={nameInputRef}
            id="inline-fn-name"
            value={name}
            onChange={(e) => handleNameChange(e.target.value)}
            placeholder="my_function"
            className="font-mono h-8 text-sm pr-8"
          />
          {isCheckingName && (
            <Loader2 className="absolute right-2.5 top-2 h-4 w-4 animate-spin text-muted-foreground" />
          )}
          {!isCheckingName && nameAvailable === true && (
            <CheckCircle2 className="absolute right-2.5 top-2 h-4 w-4 text-green-500" />
          )}
          {!isCheckingName && nameAvailable === false && (
            <AlertCircle className="absolute right-2.5 top-2 h-4 w-4 text-destructive" />
          )}
        </div>
        {validationError && (
          <p className="text-[10px] text-destructive">{validationError}</p>
        )}
      </div>

      {/* Visibility */}
      <div className="space-y-1.5">
        <Label className="text-xs">Scope</Label>
        <Select
          value={visibility}
          onValueChange={(v) => setVisibility(v as FunctionVisibility)}
        >
          <SelectTrigger className="h-8 text-xs">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="private">Private</SelectItem>
            <SelectItem value="public">Public</SelectItem>
          </SelectContent>
        </Select>
      </div>

      {/* Actions */}
      <div className="flex items-center gap-2">
        <Button
          size="sm"
          className="h-7 text-xs flex-1"
          onClick={handleCreate}
          disabled={isCreating || !name || !nameAvailable || isCheckingName}
        >
          {isCreating ? (
            <Loader2 className="h-3 w-3 mr-1 animate-spin" />
          ) : null}
          Create
        </Button>
        <Button
          size="sm"
          variant="ghost"
          className="h-7 w-7 p-0"
          onClick={onCancel}
          disabled={isCreating}
        >
          <X className="h-4 w-4" />
        </Button>
      </div>
    </div>
  );
}
