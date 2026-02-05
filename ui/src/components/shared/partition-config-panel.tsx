"use client";

/**
 * PartitionConfigPanel
 * Reusable panel for configuring partition fields for Iceberg tables.
 * Used in Create Table dialog (CTAS) and Bulk Upload (merge mode).
 */

import { useState } from "react";
import {
  ChevronDown,
  ChevronRight,
  Plus,
  X,
  HelpCircle,
  Layers,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { cn } from "@/lib/utils";

/**
 * Partition transform types supported by Iceberg.
 */
export type PartitionTransform =
  | "identity"
  | "year"
  | "month"
  | "day"
  | "hour"
  | "bucket"
  | "truncate";

/**
 * Configuration for a single partition field.
 */
export interface PartitionFieldConfig {
  source_column: string;
  transform: PartitionTransform;
  transform_arg?: number;
}

export interface PartitionConfigPanelProps {
  columns: Array<{ name: string; type: string }>;
  partitionFields: PartitionFieldConfig[];
  onChange: (fields: PartitionFieldConfig[]) => void;
  disabled?: boolean;
  defaultExpanded?: boolean;
}

/**
 * Transform metadata for UI display.
 */
const TRANSFORM_INFO: Record<
  PartitionTransform,
  {
    label: string;
    description: string;
    requiresArg: boolean;
    argLabel?: string;
    argPlaceholder?: string;
    bestFor: string;
  }
> = {
  identity: {
    label: "Identity",
    description: "Partition by exact column value",
    requiresArg: false,
    bestFor: "Low-cardinality categorical (country, status)",
  },
  year: {
    label: "Year",
    description: "Extract year from timestamp/date",
    requiresArg: false,
    bestFor: "Timestamp/date columns",
  },
  month: {
    label: "Month",
    description: "Extract year-month from timestamp/date",
    requiresArg: false,
    bestFor: "Timestamp/date columns",
  },
  day: {
    label: "Day",
    description: "Extract year-month-day from timestamp/date",
    requiresArg: false,
    bestFor: "Timestamp/date columns",
  },
  hour: {
    label: "Hour",
    description: "Extract year-month-day-hour from timestamp",
    requiresArg: false,
    bestFor: "High-volume timestamp data",
  },
  bucket: {
    label: "Bucket",
    description: "Hash into N buckets for even distribution",
    requiresArg: true,
    argLabel: "Buckets",
    argPlaceholder: "16",
    bestFor: "High-cardinality IDs (user_id, order_id)",
  },
  truncate: {
    label: "Truncate",
    description: "Truncate string to W characters",
    requiresArg: true,
    argLabel: "Width",
    argPlaceholder: "5",
    bestFor: "String prefixes (zip codes, SKUs)",
  },
};

/**
 * Column types that work well with temporal transforms.
 */
const TEMPORAL_TYPES = ["timestamp", "timestamptz", "date"];

/**
 * Column types that work well with truncate transform.
 */
const STRING_TYPES = ["string", "utf8"];

/**
 * Check if a column type is temporal.
 */
function isTemporalType(type: string): boolean {
  const lower = type.toLowerCase();
  return TEMPORAL_TYPES.some((t) => lower.includes(t));
}

/**
 * Check if a column type is string-like.
 */
function isStringType(type: string): boolean {
  const lower = type.toLowerCase();
  return STRING_TYPES.some((t) => lower.includes(t));
}

/**
 * Get applicable transforms for a column type.
 */
function getApplicableTransforms(columnType: string): PartitionTransform[] {
  const transforms: PartitionTransform[] = ["identity", "bucket"];

  if (isTemporalType(columnType)) {
    transforms.push("year", "month", "day", "hour");
  }

  if (isStringType(columnType)) {
    transforms.push("truncate");
  }

  return transforms;
}

export function PartitionConfigPanel({
  columns,
  partitionFields,
  onChange,
  disabled = false,
  defaultExpanded = false,
}: PartitionConfigPanelProps) {
  const [isOpen, setIsOpen] = useState(defaultExpanded);

  const handleAddPartition = () => {
    if (columns.length === 0) return;

    // Find a column that isn't already used
    const usedColumns = new Set(partitionFields.map((p) => p.source_column));
    const availableColumn = columns.find((c) => !usedColumns.has(c.name));

    if (!availableColumn) return;

    const newField: PartitionFieldConfig = {
      source_column: availableColumn.name,
      transform: "identity",
    };

    onChange([...partitionFields, newField]);
  };

  const handleRemovePartition = (index: number) => {
    const newFields = partitionFields.filter((_, i) => i !== index);
    onChange(newFields);
  };

  const handleFieldChange = (
    index: number,
    updates: Partial<PartitionFieldConfig>
  ) => {
    const newFields = partitionFields.map((field, i) => {
      if (i !== index) return field;

      const updated = { ...field, ...updates };

      // Clear transform_arg if transform doesn't require it
      const transformInfo = TRANSFORM_INFO[updated.transform];
      if (!transformInfo.requiresArg) {
        delete updated.transform_arg;
      }

      return updated;
    });

    onChange(newFields);
  };

  const getColumnType = (columnName: string): string => {
    const col = columns.find((c) => c.name === columnName);
    return col?.type || "unknown";
  };

  const usedColumns = new Set(partitionFields.map((p) => p.source_column));
  const canAddMore = columns.some((c) => !usedColumns.has(c.name));

  return (
    <Collapsible open={isOpen} onOpenChange={setIsOpen}>
      <CollapsibleTrigger asChild>
        <Button
          variant="ghost"
          type="button"
          className={cn(
            "w-full justify-between h-auto py-2 px-3",
            disabled && "opacity-50 cursor-not-allowed"
          )}
          disabled={disabled}
        >
          <div className="flex items-center gap-2">
            <Layers className="h-4 w-4 text-muted-foreground" />
            <span className="font-medium">Partitioning</span>
            {partitionFields.length > 0 && (
              <span className="text-xs text-muted-foreground">
                ({partitionFields.length} field{partitionFields.length !== 1 ? "s" : ""})
              </span>
            )}
            <span className="text-xs text-muted-foreground">(optional)</span>
          </div>
          {isOpen ? (
            <ChevronDown className="h-4 w-4" />
          ) : (
            <ChevronRight className="h-4 w-4" />
          )}
        </Button>
      </CollapsibleTrigger>

      <CollapsibleContent>
        <div className="border rounded-md p-3 mt-2 space-y-3">
          {/* Add partition button */}
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={handleAddPartition}
            disabled={disabled || !canAddMore || columns.length === 0}
            className="w-full"
          >
            <Plus className="h-4 w-4 mr-1" />
            Add Partition
          </Button>

          {/* Partition fields */}
          {partitionFields.map((field, index) => {
            const columnType = getColumnType(field.source_column);
            const applicableTransforms = getApplicableTransforms(columnType);
            const transformInfo = TRANSFORM_INFO[field.transform];

            return (
              <div
                key={index}
                className="border rounded-md p-3 bg-muted/30 space-y-3"
              >
                <div className="flex items-start gap-2">
                  {/* Column selector */}
                  <div className="flex-1 space-y-1">
                    <Label className="text-xs">Column</Label>
                    <Select
                      value={field.source_column}
                      onValueChange={(value) =>
                        handleFieldChange(index, { source_column: value })
                      }
                      disabled={disabled}
                    >
                      <SelectTrigger className="h-8">
                        <SelectValue placeholder="Select column" />
                      </SelectTrigger>
                      <SelectContent>
                        {columns.map((col) => (
                          <SelectItem
                            key={col.name}
                            value={col.name}
                            disabled={
                              usedColumns.has(col.name) &&
                              col.name !== field.source_column
                            }
                          >
                            <span className="font-mono text-sm">{col.name}</span>
                            <span className="ml-2 text-xs text-muted-foreground">
                              ({col.type})
                            </span>
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>

                  {/* Transform selector */}
                  <div className="flex-1 space-y-1">
                    <div className="flex items-center gap-1">
                      <Label className="text-xs">Transform</Label>
                      <TooltipProvider>
                        <Tooltip>
                          <TooltipTrigger asChild>
                            <HelpCircle className="h-3 w-3 text-muted-foreground cursor-help" />
                          </TooltipTrigger>
                          <TooltipContent side="top" className="max-w-64">
                            <p className="font-medium">{transformInfo.label}</p>
                            <p className="text-xs text-muted-foreground mt-1">
                              {transformInfo.description}
                            </p>
                            <p className="text-xs text-muted-foreground mt-1">
                              Best for: {transformInfo.bestFor}
                            </p>
                          </TooltipContent>
                        </Tooltip>
                      </TooltipProvider>
                    </div>
                    <Select
                      value={field.transform}
                      onValueChange={(value) =>
                        handleFieldChange(index, {
                          transform: value as PartitionTransform,
                        })
                      }
                      disabled={disabled}
                    >
                      <SelectTrigger className="h-8">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {applicableTransforms.map((t) => (
                          <SelectItem key={t} value={t}>
                            {TRANSFORM_INFO[t].label}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>

                  {/* Transform argument (for bucket/truncate) */}
                  {transformInfo.requiresArg && (
                    <div className="w-20 space-y-1">
                      <Label className="text-xs">{transformInfo.argLabel}</Label>
                      <Input
                        type="number"
                        min={1}
                        value={field.transform_arg || ""}
                        onChange={(e) => {
                          const parsed = parseInt(e.target.value, 10);
                          handleFieldChange(index, {
                            transform_arg: !isNaN(parsed) && parsed > 0 ? parsed : undefined,
                          });
                        }}
                        placeholder={transformInfo.argPlaceholder}
                        className="h-8"
                        disabled={disabled}
                      />
                    </div>
                  )}

                  {/* Remove button */}
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    onClick={() => handleRemovePartition(index)}
                    disabled={disabled}
                    className="h-8 w-8 mt-5 text-muted-foreground hover:text-destructive"
                    aria-label="Remove partition"
                  >
                    <X className="h-4 w-4" />
                  </Button>
                </div>

                {/* Warning for incompatible transform */}
                {!applicableTransforms.includes(field.transform) && (
                  <p className="text-xs text-amber-500">
                    Transform &quot;{field.transform}&quot; may not be optimal for {columnType} columns
                  </p>
                )}

                {/* Warning for missing transform_arg */}
                {transformInfo.requiresArg && !field.transform_arg && (
                  <p className="text-xs text-amber-500">
                    {transformInfo.argLabel} is required for {field.transform} transform
                  </p>
                )}
              </div>
            );
          })}

          {/* Empty state */}
          {partitionFields.length === 0 && (
            <p className="text-xs text-muted-foreground text-center py-2">
              Partitioning improves query performance for large tables by organizing data into folders.
            </p>
          )}

          {/* Help text */}
          {partitionFields.length > 0 && (
            <div className="text-xs text-muted-foreground space-y-1 pt-2 border-t">
              <p className="font-medium">Partition Tips:</p>
              <ul className="list-disc list-inside space-y-0.5 ml-1">
                <li>Use <span className="font-mono">year/month/day</span> for date columns</li>
                <li>Use <span className="font-mono">bucket</span> for high-cardinality IDs</li>
                <li>Use <span className="font-mono">identity</span> for low-cardinality categorical data</li>
              </ul>
            </div>
          )}
        </div>
      </CollapsibleContent>
    </Collapsible>
  );
}
