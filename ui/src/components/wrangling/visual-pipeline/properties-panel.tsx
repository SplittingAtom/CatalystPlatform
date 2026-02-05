"use client";

/**
 * Properties Panel
 * Dynamic form for editing selected node configuration
 */

import { useMemo } from "react";
import { Settings2, X } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import { usePipeline } from "./context/pipeline-context";
import { getOperationMeta } from "./utils/operation-registry";
import { PipelineNode } from "./types";

// Import operation forms
import { FilterForm } from "./operation-forms/filter-form";
import { SelectForm } from "./operation-forms/select-form";
import { SortForm } from "./operation-forms/sort-form";
import { GroupByForm } from "./operation-forms/group-by-form";
import { RenameForm } from "./operation-forms/rename-form";
import { DropForm } from "./operation-forms/drop-form";
import { CastForm } from "./operation-forms/cast-form";
import { FillNullForm } from "./operation-forms/fill-null-form";
import { HeadTailForm } from "./operation-forms/head-tail-form";
import { UniqueForm } from "./operation-forms/unique-form";
import { SaveToExistingForm } from "./operation-forms/save-to-existing-form";
import { SaveToNewForm } from "./operation-forms/save-to-new-form";
// Phase 2 forms
import { SliceForm } from "./operation-forms/slice-form";
import { SampleForm } from "./operation-forms/sample-form";
import { WithColumnForm } from "./operation-forms/with-column-form";
import { ReorderForm } from "./operation-forms/reorder-form";
import { TopKForm } from "./operation-forms/top-k-form";
import { PivotForm } from "./operation-forms/pivot-form";
import { UnpivotForm } from "./operation-forms/unpivot-form";
import { JoinForm } from "./operation-forms/join-form";
import { ConcatForm } from "./operation-forms/concat-form";
import { StringTransformForm } from "./operation-forms/string-transform-form";
import { StringPatternForm } from "./operation-forms/string-pattern-form";
import { StringSplitForm } from "./operation-forms/string-split-form";
import { StringConcatForm } from "./operation-forms/string-concat-form";
import { DateTimeForm } from "./operation-forms/datetime-form";
import { DropNullsForm } from "./operation-forms/drop-nulls-form";
import { ExplodeForm } from "./operation-forms/explode-form";
import { FlattenForm } from "./operation-forms/flatten-form";
import { ArithmeticForm } from "./operation-forms/arithmetic-form";
import { WindowForm } from "./operation-forms/window-form";
import { RollingForm } from "./operation-forms/rolling-form";
import { WhenThenForm } from "./operation-forms/when-then-form";

interface PropertiesPanelProps {
  onClose?: () => void;
}

export function PropertiesPanel({ onClose }: PropertiesPanelProps) {
  const { selectedNode, sourceSchema, updateNodeConfig, selectNode } = usePipeline();

  // Get the columns available for the selected node
  // In a more sophisticated implementation, this would track schema through the pipeline
  const availableColumns = useMemo(() => {
    return sourceSchema.map((col) => col.name);
  }, [sourceSchema]);

  const columnTypes = useMemo(() => {
    const types: Record<string, string> = {};
    for (const col of sourceSchema) {
      types[col.name] = col.dtype;
    }
    return types;
  }, [sourceSchema]);

  if (!selectedNode) {
    return (
      <Card className="h-full flex flex-col">
        <CardHeader className="py-3 flex-shrink-0">
          <CardTitle className="text-sm flex items-center gap-2">
            <Settings2 className="h-4 w-4" />
            Properties
          </CardTitle>
        </CardHeader>
        <CardContent className="flex-1 flex items-center justify-center">
          <p className="text-sm text-muted-foreground text-center">
            Select an operation to edit its properties
          </p>
        </CardContent>
      </Card>
    );
  }

  // After the null check, TypeScript knows selectedNode is not null
  const node: PipelineNode = selectedNode;
  const meta = getOperationMeta(node.type);

  function handleConfigChange(config: Record<string, unknown>) {
    updateNodeConfig(node.id, config);
  }

  function handleClose() {
    selectNode(null);
    onClose?.();
  }

  // Render the appropriate form based on operation type
  function renderForm() {
    const commonProps = {
      config: node.config,
      onChange: handleConfigChange,
      columns: availableColumns,
      columnTypes,
    };

    switch (node.type) {
      // Phase 1 - Selection & Filtering
      case "filter":
        return <FilterForm {...commonProps} />;
      case "select":
        return <SelectForm {...commonProps} />;
      case "head":
      case "tail":
        return <HeadTailForm {...commonProps} operationType={node.type} />;
      case "unique":
        return <UniqueForm {...commonProps} />;
      // Phase 2 - Selection
      case "slice":
        return <SliceForm {...commonProps} />;
      case "sample":
        return <SampleForm {...commonProps} />;

      // Phase 1 - Column Operations
      case "rename":
        return <RenameForm {...commonProps} />;
      case "drop":
        return <DropForm {...commonProps} />;
      case "cast":
        return <CastForm {...commonProps} />;
      // Phase 2 - Column Operations
      case "with_column":
        return <WithColumnForm {...commonProps} />;
      case "reorder":
        return <ReorderForm {...commonProps} />;

      // Phase 1 - Sorting
      case "sort":
        return <SortForm {...commonProps} />;
      // Phase 2 - Sorting
      case "top_k":
        return <TopKForm {...commonProps} />;

      // Phase 1 - Aggregations
      case "group_by":
        return <GroupByForm {...commonProps} />;
      // Phase 2 - Aggregations
      case "pivot":
        return <PivotForm {...commonProps} />;
      case "unpivot":
        return <UnpivotForm {...commonProps} />;

      // Phase 2 - Joins
      case "join":
        return <JoinForm {...commonProps} />;
      case "concat":
        return <ConcatForm {...commonProps} />;

      // Phase 2 - String Operations
      case "str_lower":
      case "str_upper":
      case "str_strip":
        return <StringTransformForm {...commonProps} operationType={node.type} />;
      case "str_replace":
      case "str_extract":
      case "str_contains":
        return <StringPatternForm {...commonProps} operationType={node.type} />;
      case "str_split":
        return <StringSplitForm {...commonProps} />;
      case "str_concat":
        return <StringConcatForm {...commonProps} />;

      // Phase 2 - DateTime Operations
      case "dt_extract":
      case "dt_truncate":
      case "dt_offset":
        return <DateTimeForm {...commonProps} operationType={node.type} />;

      // Phase 1 - Null Handling
      case "fill_null":
        return <FillNullForm {...commonProps} />;
      // Phase 2 - Null Handling
      case "drop_nulls":
        return <DropNullsForm {...commonProps} />;

      // Phase 2 - Expressions
      case "arithmetic":
        return <ArithmeticForm {...commonProps} />;
      case "window":
        return <WindowForm {...commonProps} />;
      case "rolling":
        return <RollingForm {...commonProps} />;
      case "when_then":
        return <WhenThenForm {...commonProps} />;

      // Phase 2 - Nested Data
      case "explode":
        return <ExplodeForm {...commonProps} />;
      case "flatten":
        return <FlattenForm {...commonProps} />;

      // Phase 1 - Datalake Operations
      case "save_to_existing":
        return <SaveToExistingForm {...commonProps} />;
      case "save_to_new":
        return <SaveToNewForm {...commonProps} />;

      default:
        // Fallback for any future operations
        return (
          <div className="space-y-4">
            <p className="text-sm text-muted-foreground">
              Configuration form not yet implemented
            </p>
            <pre className="text-xs p-2 bg-muted rounded overflow-auto">
              {JSON.stringify(node.config, null, 2)}
            </pre>
          </div>
        );
    }
  }

  return (
    <Card className="h-full flex flex-col">
      <CardHeader className="py-3 flex-shrink-0">
        <div className="flex items-center justify-between">
          <CardTitle className="text-sm flex items-center gap-2">
            <Settings2 className="h-4 w-4" />
            {meta.label}
            {meta.phase === 2 && (
              <Badge variant="outline" className="text-[10px]">
                P2
              </Badge>
            )}
          </CardTitle>
          <Button variant="ghost" size="icon" className="h-6 w-6" onClick={handleClose} aria-label="Close properties panel">
            <X className="h-4 w-4" />
          </Button>
        </div>
        <p className="text-xs text-muted-foreground">{meta.description}</p>
      </CardHeader>
      <CardContent className="flex-1 p-0 overflow-hidden">
        <ScrollArea className="h-full">
          <div className="p-4">{renderForm()}</div>
        </ScrollArea>
      </CardContent>
    </Card>
  );
}
