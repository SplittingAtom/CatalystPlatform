"use client";

import { useState, useEffect, useMemo } from "react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Loader2, History, ChevronDown, ChevronRight, Plus, Minus, Edit2, ArrowRight } from "lucide-react";
import { getSchemaHistory } from "@/lib/api";
import type { SchemaVersion, ColumnDefinition } from "@/types/tables";

interface SchemaHistoryDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  namespace: string;
  tableName: string;
}

type DiffType = "added" | "removed" | "modified" | "unchanged";

interface FieldDiff {
  field: ColumnDefinition;
  diffType: DiffType;
  oldField?: ColumnDefinition;
  changes?: string[];
}

function computeSchemaDiff(
  oldSchema: ColumnDefinition[],
  newSchema: ColumnDefinition[]
): FieldDiff[] {
  const diffs: FieldDiff[] = [];
  const oldFieldMap = new Map(oldSchema.map((f) => [f.field_id, f]));
  const newFieldMap = new Map(newSchema.map((f) => [f.field_id, f]));

  // Check for added and modified fields
  for (const newField of newSchema) {
    const oldField = oldFieldMap.get(newField.field_id);
    if (!oldField) {
      // Field was added
      diffs.push({ field: newField, diffType: "added" });
    } else {
      // Check for modifications
      const changes: string[] = [];
      if (oldField.name !== newField.name) {
        changes.push(`renamed: ${oldField.name} → ${newField.name}`);
      }
      if (oldField.type !== newField.type) {
        changes.push(`type: ${oldField.type} → ${newField.type}`);
      }
      if (oldField.nullable !== newField.nullable) {
        changes.push(newField.nullable ? "made optional" : "made required");
      }
      if (oldField.doc !== newField.doc) {
        changes.push("documentation updated");
      }

      if (changes.length > 0) {
        diffs.push({ field: newField, diffType: "modified", oldField, changes });
      } else {
        diffs.push({ field: newField, diffType: "unchanged" });
      }
    }
  }

  // Check for removed fields
  for (const oldField of oldSchema) {
    if (!newFieldMap.has(oldField.field_id)) {
      diffs.push({ field: oldField, diffType: "removed" });
    }
  }

  // Sort by field_id for consistent ordering
  return diffs.sort((a, b) => a.field.field_id - b.field.field_id);
}

function DiffBadge({ type }: { type: DiffType }) {
  switch (type) {
    case "added":
      return (
        <Badge className="bg-green-100 text-green-800 dark:bg-green-900/30 dark:text-green-400">
          <Plus className="h-3 w-3 mr-1" />
          Added
        </Badge>
      );
    case "removed":
      return (
        <Badge className="bg-red-100 text-red-800 dark:bg-red-900/30 dark:text-red-400">
          <Minus className="h-3 w-3 mr-1" />
          Removed
        </Badge>
      );
    case "modified":
      return (
        <Badge className="bg-amber-100 text-amber-800 dark:bg-amber-900/30 dark:text-amber-400">
          <Edit2 className="h-3 w-3 mr-1" />
          Modified
        </Badge>
      );
    default:
      return null;
  }
}

export function SchemaHistoryDialog({
  open,
  onOpenChange,
  namespace,
  tableName,
}: SchemaHistoryDialogProps) {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [schemas, setSchemas] = useState<SchemaVersion[]>([]);
  const [expandedVersions, setExpandedVersions] = useState<Set<number>>(new Set());
  const [activeTab, setActiveTab] = useState<"versions" | "diff">("versions");
  const [compareFrom, setCompareFrom] = useState<string>("");
  const [compareTo, setCompareTo] = useState<string>("");

  useEffect(() => {
    if (open) {
      loadHistory();
    }
  }, [open, namespace, tableName]);

  async function loadHistory() {
    setLoading(true);
    setError(null);

    const result = await getSchemaHistory(namespace, tableName);

    setLoading(false);

    if (result.error) {
      setError(result.error);
      return;
    }

    if (result.data) {
      setSchemas(result.data.schemas);
      // Expand the latest version by default
      if (result.data.schemas.length > 0) {
        setExpandedVersions(new Set([result.data.schemas[0].schema_id]));
        // Set default comparison (latest vs previous)
        if (result.data.schemas.length >= 2) {
          setCompareFrom(String(result.data.schemas[1].schema_id));
          setCompareTo(String(result.data.schemas[0].schema_id));
        }
      }
    }
  }

  function toggleVersion(schemaId: number) {
    setExpandedVersions((prev) => {
      const next = new Set(prev);
      if (next.has(schemaId)) {
        next.delete(schemaId);
      } else {
        next.add(schemaId);
      }
      return next;
    });
  }

  const diffResult = useMemo(() => {
    if (!compareFrom || !compareTo) return null;
    const fromSchema = schemas.find((s) => String(s.schema_id) === compareFrom);
    const toSchema = schemas.find((s) => String(s.schema_id) === compareTo);
    if (!fromSchema || !toSchema) return null;
    return computeSchemaDiff(fromSchema.fields, toSchema.fields);
  }, [compareFrom, compareTo, schemas]);

  const diffStats = useMemo(() => {
    if (!diffResult) return { added: 0, removed: 0, modified: 0 };
    return {
      added: diffResult.filter((d) => d.diffType === "added").length,
      removed: diffResult.filter((d) => d.diffType === "removed").length,
      modified: diffResult.filter((d) => d.diffType === "modified").length,
    };
  }, [diffResult]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[700px] max-h-[85vh]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <History className="h-5 w-5" />
            Schema History
          </DialogTitle>
          <DialogDescription>
            View schema versions and changes for{" "}
            <code className="font-mono text-xs bg-muted px-1 py-0.5 rounded">
              {namespace}.{tableName}
            </code>
          </DialogDescription>
        </DialogHeader>

        {loading ? (
          <div className="flex items-center justify-center py-8">
            <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
          </div>
        ) : error ? (
          <div className="text-center py-8 text-destructive">{error}</div>
        ) : schemas.length === 0 ? (
          <div className="text-center py-8 text-muted-foreground">
            No schema history available
          </div>
        ) : (
          <Tabs value={activeTab} onValueChange={(v) => setActiveTab(v as "versions" | "diff")}>
            <TabsList className="grid w-full grid-cols-2">
              <TabsTrigger value="versions">All Versions</TabsTrigger>
              <TabsTrigger value="diff" disabled={schemas.length < 2}>
                Compare Versions
              </TabsTrigger>
            </TabsList>

            {/* All Versions Tab */}
            <TabsContent value="versions">
              <ScrollArea className="max-h-[55vh]">
                <div className="space-y-2 pr-4">
                  {schemas.map((schema, index) => (
                    <div
                      key={schema.schema_id}
                      className="border rounded-lg overflow-hidden"
                    >
                      <button
                        onClick={() => toggleVersion(schema.schema_id)}
                        className="w-full flex items-center justify-between p-3 hover:bg-accent/50 transition-colors"
                      >
                        <div className="flex items-center gap-2">
                          {expandedVersions.has(schema.schema_id) ? (
                            <ChevronDown className="h-4 w-4" />
                          ) : (
                            <ChevronRight className="h-4 w-4" />
                          )}
                          <span className="font-medium">
                            Schema #{schema.schema_id}
                          </span>
                          {index === 0 && (
                            <Badge variant="default">Current</Badge>
                          )}
                        </div>
                        <Badge variant="secondary">
                          {schema.fields.length} columns
                        </Badge>
                      </button>

                      {expandedVersions.has(schema.schema_id) && (
                        <div className="border-t bg-muted/30">
                          <table className="w-full text-sm">
                            <thead className="bg-muted/50">
                              <tr>
                                <th className="px-3 py-2 text-left font-medium">ID</th>
                                <th className="px-3 py-2 text-left font-medium">Column</th>
                                <th className="px-3 py-2 text-left font-medium">Type</th>
                                <th className="px-3 py-2 text-left font-medium">Nullable</th>
                              </tr>
                            </thead>
                            <tbody>
                              {schema.fields.map((field) => (
                                <tr key={field.field_id} className="border-t border-muted">
                                  <td className="px-3 py-1.5 text-muted-foreground font-mono text-xs">
                                    {field.field_id}
                                  </td>
                                  <td className="px-3 py-1.5 font-mono">
                                    {field.name}
                                  </td>
                                  <td className="px-3 py-1.5">
                                    <Badge variant="outline" className="font-mono">
                                      {field.type}
                                    </Badge>
                                  </td>
                                  <td className="px-3 py-1.5">
                                    {field.nullable ? "Yes" : "No"}
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </ScrollArea>
            </TabsContent>

            {/* Compare Versions Tab */}
            <TabsContent value="diff">
              <div className="space-y-4">
                {/* Version Selectors */}
                <div className="flex items-center gap-3">
                  <div className="flex-1">
                    <label className="text-sm font-medium mb-1 block">From</label>
                    <Select value={compareFrom} onValueChange={setCompareFrom}>
                      <SelectTrigger>
                        <SelectValue placeholder="Select version" />
                      </SelectTrigger>
                      <SelectContent>
                        {schemas.map((schema, index) => (
                          <SelectItem key={schema.schema_id} value={String(schema.schema_id)}>
                            Schema #{schema.schema_id}
                            {index === 0 ? " (Current)" : ""}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                  <ArrowRight className="h-5 w-5 text-muted-foreground mt-6" />
                  <div className="flex-1">
                    <label className="text-sm font-medium mb-1 block">To</label>
                    <Select value={compareTo} onValueChange={setCompareTo}>
                      <SelectTrigger>
                        <SelectValue placeholder="Select version" />
                      </SelectTrigger>
                      <SelectContent>
                        {schemas.map((schema, index) => (
                          <SelectItem key={schema.schema_id} value={String(schema.schema_id)}>
                            Schema #{schema.schema_id}
                            {index === 0 ? " (Current)" : ""}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                </div>

                {/* Diff Stats */}
                {diffResult && (
                  <div className="flex items-center gap-4 text-sm">
                    <span className="text-muted-foreground">Changes:</span>
                    {diffStats.added > 0 && (
                      <span className="flex items-center gap-1 text-green-600 dark:text-green-400">
                        <Plus className="h-3.5 w-3.5" />
                        {diffStats.added} added
                      </span>
                    )}
                    {diffStats.removed > 0 && (
                      <span className="flex items-center gap-1 text-red-600 dark:text-red-400">
                        <Minus className="h-3.5 w-3.5" />
                        {diffStats.removed} removed
                      </span>
                    )}
                    {diffStats.modified > 0 && (
                      <span className="flex items-center gap-1 text-amber-600 dark:text-amber-400">
                        <Edit2 className="h-3.5 w-3.5" />
                        {diffStats.modified} modified
                      </span>
                    )}
                    {diffStats.added === 0 && diffStats.removed === 0 && diffStats.modified === 0 && (
                      <span className="text-muted-foreground">No differences</span>
                    )}
                  </div>
                )}

                {/* Diff Table */}
                <ScrollArea className="max-h-[45vh]">
                  {diffResult && diffResult.length > 0 ? (
                    <div className="border rounded-md overflow-hidden">
                      <table className="w-full text-sm">
                        <thead className="bg-muted">
                          <tr>
                            <th className="px-3 py-2 text-left font-medium">ID</th>
                            <th className="px-3 py-2 text-left font-medium">Column</th>
                            <th className="px-3 py-2 text-left font-medium">Type</th>
                            <th className="px-3 py-2 text-left font-medium">Status</th>
                            <th className="px-3 py-2 text-left font-medium">Details</th>
                          </tr>
                        </thead>
                        <tbody>
                          {diffResult.map((diff) => (
                            <tr
                              key={diff.field.field_id}
                              className={`border-t ${
                                diff.diffType === "added"
                                  ? "bg-green-50 dark:bg-green-900/10"
                                  : diff.diffType === "removed"
                                  ? "bg-red-50 dark:bg-red-900/10"
                                  : diff.diffType === "modified"
                                  ? "bg-amber-50 dark:bg-amber-900/10"
                                  : ""
                              }`}
                            >
                              <td className="px-3 py-2 text-muted-foreground font-mono text-xs">
                                {diff.field.field_id}
                              </td>
                              <td className="px-3 py-2 font-mono">
                                {diff.diffType === "removed" ? (
                                  <span className="line-through text-red-600 dark:text-red-400">
                                    {diff.field.name}
                                  </span>
                                ) : (
                                  diff.field.name
                                )}
                              </td>
                              <td className="px-3 py-2">
                                <Badge variant="outline" className="font-mono">
                                  {diff.field.type}
                                </Badge>
                              </td>
                              <td className="px-3 py-2">
                                <DiffBadge type={diff.diffType} />
                              </td>
                              <td className="px-3 py-2 text-xs text-muted-foreground">
                                {diff.changes?.join(", ")}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  ) : compareFrom && compareTo ? (
                    <div className="text-center py-8 text-muted-foreground">
                      No differences between selected versions
                    </div>
                  ) : (
                    <div className="text-center py-8 text-muted-foreground">
                      Select two versions to compare
                    </div>
                  )}
                </ScrollArea>
              </div>
            </TabsContent>
          </Tabs>
        )}

        <div className="flex justify-end pt-4 border-t">
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Close
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
