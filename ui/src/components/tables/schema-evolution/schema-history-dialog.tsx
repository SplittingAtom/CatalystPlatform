"use client";

import { useState, useEffect } from "react";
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
import { Loader2, History, ChevronDown, ChevronRight } from "lucide-react";
import { getSchemaHistory } from "@/lib/api";
import type { SchemaVersion, ColumnDefinition } from "@/types/tables";

interface SchemaHistoryDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  namespace: string;
  tableName: string;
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

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[600px] max-h-[80vh]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <History className="h-5 w-5" />
            Schema History
          </DialogTitle>
          <DialogDescription>
            View schema versions for{" "}
            <code className="font-mono text-xs bg-muted px-1 py-0.5 rounded">
              {namespace}.{tableName}
            </code>
          </DialogDescription>
        </DialogHeader>

        <ScrollArea className="max-h-[60vh]">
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
          )}
        </ScrollArea>

        <div className="flex justify-end pt-4 border-t">
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Close
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
