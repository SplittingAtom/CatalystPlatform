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
      case "filter":
        return <FilterForm {...commonProps} />;
      case "select":
        return <SelectForm {...commonProps} />;
      case "sort":
        return <SortForm {...commonProps} />;
      case "group_by":
        return <GroupByForm {...commonProps} />;
      case "rename":
        return <RenameForm {...commonProps} />;
      case "drop":
        return <DropForm {...commonProps} />;
      case "cast":
        return <CastForm {...commonProps} />;
      case "fill_null":
        return <FillNullForm {...commonProps} />;
      case "head":
      case "tail":
        return <HeadTailForm {...commonProps} operationType={node.type} />;
      case "unique":
        return <UniqueForm {...commonProps} />;
      default:
        // Phase 2 operations - show raw config editor
        return (
          <div className="space-y-4">
            <p className="text-sm text-muted-foreground">
              Configuration form coming in Phase 2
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
          <Button variant="ghost" size="icon" className="h-6 w-6" onClick={handleClose}>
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
