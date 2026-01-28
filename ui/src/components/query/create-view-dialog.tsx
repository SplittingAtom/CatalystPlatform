"use client";

/**
 * Create View Dialog
 * Dialog for creating a View from the current SQL query
 */

import { useState, useEffect } from "react";
import { Loader2, Eye, AlertCircle, CheckCircle2, Globe, Lock } from "lucide-react";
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
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { createView } from "@/lib/views-api";
import type { ViewVisibility } from "@/types/views";

interface CreateViewDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  sql: string;
  onSuccess?: (viewName: string, identifier: string) => void;
}

// Validation pattern for view name parts
const NAME_PATTERN = /^[a-z][a-z0-9_]*$/;

// Pattern to match table references in SQL (catalog.namespace.table format)
// Matches identifiers that can be quoted or unquoted
const TABLE_REFERENCE_PATTERN = /\bFROM\s+["']?([a-z][a-z0-9_]*)["']?\.["']?([a-z][a-z0-9_]*)["']?\.["']?([a-z][a-z0-9_]*)["']?/i;

/**
 * Extract catalog and namespace from SQL query
 * Looks for patterns like: FROM catalog.namespace.table
 */
function extractCatalogNamespace(sql: string): { catalog: string; namespace: string } | null {
  const match = sql.match(TABLE_REFERENCE_PATTERN);
  if (match) {
    return {
      catalog: match[1].toLowerCase(),
      namespace: match[2].toLowerCase(),
    };
  }
  return null;
}

export function CreateViewDialog({
  open,
  onOpenChange,
  sql,
  onSuccess,
}: CreateViewDialogProps) {
  // Form state
  const [catalog, setCatalog] = useState("");
  const [namespace, setNamespace] = useState("");
  const [viewName, setViewName] = useState("");
  const [visibility, setVisibility] = useState<ViewVisibility>("private");
  const [description, setDescription] = useState("");

  // UI state
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<{ name: string; identifier: string } | null>(null);

  // Prepopulate catalog/namespace from SQL when dialog opens
  useEffect(() => {
    if (open) {
      setError(null);
      setSuccess(null);

      // Extract catalog and namespace from SQL
      const extracted = extractCatalogNamespace(sql);
      if (extracted) {
        setCatalog(extracted.catalog);
        setNamespace(extracted.namespace);
      }
    }
  }, [open, sql]);

  // Validate individual name part
  const isValidName = (name: string): boolean => {
    return name === "" || NAME_PATTERN.test(name);
  };

  // Build full view identifier
  const getIdentifier = (): string => {
    return `${catalog}.${namespace}.${viewName}`;
  };

  // Check if form is valid
  const isFormValid = (): boolean => {
    return (
      catalog.length > 0 &&
      namespace.length > 0 &&
      viewName.length > 0 &&
      isValidName(catalog) &&
      isValidName(namespace) &&
      isValidName(viewName) &&
      sql.trim().length > 0
    );
  };

  async function handleSubmit() {
    if (!isFormValid()) return;

    setLoading(true);
    setError(null);
    setSuccess(null);

    try {
      const response = await createView({
        name: viewName,
        catalog,
        namespace,
        sql: sql.trim(),
        description: description.trim() || undefined,
        visibility,
      });

      if (response.error) {
        setError(response.error);
      } else if (response.data) {
        const identifier = `${response.data.catalog}.${response.data.namespace}.${response.data.name}`;
        setSuccess({
          name: response.data.name,
          identifier,
        });
        onSuccess?.(response.data.name, identifier);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "An unexpected error occurred");
    } finally {
      setLoading(false);
    }
  }

  function handleClose() {
    if (!loading) {
      onOpenChange(false);
      // Reset form after a delay
      setTimeout(() => {
        setCatalog("");
        setNamespace("");
        setViewName("");
        setVisibility("private");
        setDescription("");
        setError(null);
        setSuccess(null);
      }, 200);
    }
  }

  return (
    <Dialog open={open} onOpenChange={handleClose}>
      <DialogContent className="sm:max-w-[500px]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Eye className="h-5 w-5 text-purple-500" />
            Create View
          </DialogTitle>
          <DialogDescription>
            Save this SQL query as a reusable View in the catalog
          </DialogDescription>
        </DialogHeader>

        {/* Success message */}
        {success && (
          <Alert className="border-green-200 bg-green-50 dark:border-green-800 dark:bg-green-950">
            <CheckCircle2 className="h-4 w-4 text-green-600 dark:text-green-400" />
            <AlertDescription className="text-green-700 dark:text-green-300">
              View created successfully:{" "}
              <span className="font-mono">{success.identifier}</span>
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

        {!success && (
          <div className="space-y-4">
            {/* Location inputs */}
            <div className="grid grid-cols-3 gap-3">
              <div className="space-y-2">
                <Label htmlFor="catalog">Catalog</Label>
                <Input
                  id="catalog"
                  placeholder="e.g., analytics"
                  value={catalog}
                  onChange={(e) => setCatalog(e.target.value.toLowerCase().trim())}
                  className={!isValidName(catalog) ? "border-destructive" : ""}
                  disabled={loading}
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="namespace">Namespace</Label>
                <Input
                  id="namespace"
                  placeholder="e.g., reports"
                  value={namespace}
                  onChange={(e) => setNamespace(e.target.value.toLowerCase().trim())}
                  className={!isValidName(namespace) ? "border-destructive" : ""}
                  disabled={loading}
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="viewName">View Name</Label>
                <Input
                  id="viewName"
                  placeholder="e.g., daily_stats"
                  value={viewName}
                  onChange={(e) => setViewName(e.target.value.toLowerCase().trim())}
                  className={!isValidName(viewName) ? "border-destructive" : ""}
                  disabled={loading}
                  autoFocus
                />
              </div>
            </div>

            {catalog && namespace && viewName && (
              <p className="text-sm">
                View identifier:{" "}
                <span className="font-mono font-medium text-purple-600 dark:text-purple-400">
                  {getIdentifier()}
                </span>
              </p>
            )}

            <p className="text-xs text-muted-foreground">
              Names must be lowercase, start with a letter, and contain only letters, numbers, and underscores.
            </p>

            {/* Description (optional) */}
            <div className="space-y-2">
              <Label htmlFor="description">Description (optional)</Label>
              <Input
                id="description"
                placeholder="What does this view show?"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                disabled={loading}
              />
            </div>

            {/* Visibility selector */}
            <div className="space-y-3">
              <Label>Visibility</Label>
              <RadioGroup
                value={visibility}
                onValueChange={(v) => setVisibility(v as ViewVisibility)}
                className="grid grid-cols-2 gap-3"
                disabled={loading}
              >
                <Label
                  htmlFor="private"
                  className={`flex items-center gap-3 p-3 border rounded-lg cursor-pointer transition-colors ${
                    visibility === "private"
                      ? "border-primary bg-primary/5"
                      : "border-border hover:bg-muted/50"
                  }`}
                >
                  <RadioGroupItem value="private" id="private" />
                  <div className="flex items-center gap-2">
                    <Lock className="h-4 w-4 text-muted-foreground" />
                    <div>
                      <div className="font-medium text-sm">Private</div>
                      <div className="text-xs text-muted-foreground">Only you can see this view</div>
                    </div>
                  </div>
                </Label>
                <Label
                  htmlFor="public"
                  className={`flex items-center gap-3 p-3 border rounded-lg cursor-pointer transition-colors ${
                    visibility === "public"
                      ? "border-primary bg-primary/5"
                      : "border-border hover:bg-muted/50"
                  }`}
                >
                  <RadioGroupItem value="public" id="public" />
                  <div className="flex items-center gap-2">
                    <Globe className="h-4 w-4 text-muted-foreground" />
                    <div>
                      <div className="font-medium text-sm">Public</div>
                      <div className="text-xs text-muted-foreground">Anyone can see this view</div>
                    </div>
                  </div>
                </Label>
              </RadioGroup>
            </div>

            {/* SQL Preview */}
            <div className="space-y-2">
              <Label>SQL Query</Label>
              <div className="p-3 rounded-md border bg-muted/30 font-mono text-xs max-h-24 overflow-y-auto whitespace-pre-wrap">
                {sql}
              </div>
            </div>
          </div>
        )}

        {/* Actions */}
        <div className="flex justify-end gap-2 pt-2">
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
                  <Eye className="h-4 w-4 mr-1" />
                  Create View
                </>
              )}
            </Button>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
