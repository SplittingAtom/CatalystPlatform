"use client";

import { useState, useEffect, useCallback } from "react";
import { FileText, Database, Clock, Copy, Check, Plus, Edit, Trash2, History, RotateCcw } from "lucide-react";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import type { FullTableInfo } from "@/lib/api";
import type { DataPolicy } from "@/types/data-policies";
import type { ColumnDefinition, SnapshotInfo, PartitionSpec } from "@/types/tables";
import {
  AddColumnDialog,
  EditColumnDialog,
  DropColumnDialog,
  SchemaHistoryDialog,
  DeleteRowsDialog,
  RollbackDialog,
  UpdateRowsDialog,
  TimeTravelViewer,
} from "@/components/tables";
import { formatTimestamp, formatBytes } from "./utils";
import { NodePoliciesSection } from "./node-policies-section";

interface TablePanelProps {
  info: FullTableInfo;
  tablePath: string;
  partitionSpec: PartitionSpec | null;
  onRefresh?: () => void;
  policies?: DataPolicy[];
  canReadPolicies?: boolean;
  canWritePolicies?: boolean;
}

export function TablePanel({
  info,
  tablePath,
  partitionSpec,
  onRefresh,
  policies = [],
  canReadPolicies = false,
  canWritePolicies = false,
}: TablePanelProps) {
  const [copied, setCopied] = useState(false);

  // Schema evolution dialog states
  const [addColumnOpen, setAddColumnOpen] = useState(false);
  const [editColumnOpen, setEditColumnOpen] = useState(false);
  const [dropColumnOpen, setDropColumnOpen] = useState(false);
  const [schemaHistoryOpen, setSchemaHistoryOpen] = useState(false);
  const [selectedColumn, setSelectedColumn] = useState<ColumnDefinition | null>(null);

  // Row operations dialog states
  const [deleteRowsOpen, setDeleteRowsOpen] = useState(false);
  const [updateRowsOpen, setUpdateRowsOpen] = useState(false);
  const [rollbackOpen, setRollbackOpen] = useState(false);
  const [timeTravelOpen, setTimeTravelOpen] = useState(false);

  // Local schema state for optimistic updates
  const [schema, setSchema] = useState<ColumnDefinition[]>(info.schema);

  // Update local schema when info changes
  useEffect(() => {
    setSchema(info.schema);
  }, [info.schema]);

  // Parse table path for API calls: catalog.namespace.table
  const pathParts = tablePath.split(".");
  const catalogName = pathParts[0];
  const namespaceName = pathParts.slice(1, -1).join(".");
  const namespace = pathParts.slice(0, -1).join(".");
  const tableName = pathParts[pathParts.length - 1];

  const handleCopyPath = useCallback(() => {
    try {
      if (navigator.clipboard?.writeText) {
        navigator.clipboard.writeText(tablePath);
      } else {
        const textArea = document.createElement("textarea");
        textArea.value = tablePath;
        textArea.style.position = "fixed";
        textArea.style.left = "-9999px";
        document.body.appendChild(textArea);
        textArea.select();
        document.execCommand("copy");
        document.body.removeChild(textArea);
      }
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      // Silent fail
    }
  }, [tablePath]);

  function handleEditColumn(column: ColumnDefinition) {
    setSelectedColumn(column);
    setEditColumnOpen(true);
  }

  function handleDropColumn(column: ColumnDefinition) {
    setSelectedColumn(column);
    setDropColumnOpen(true);
  }

  function handleSchemaUpdate(newSchema: ColumnDefinition[]) {
    setSchema(newSchema);
    onRefresh?.();
  }

  function handleRowOperationSuccess() {
    onRefresh?.();
  }

  return (
    <>
      <Tabs defaultValue="schema" className="space-y-4">
        <TabsList>
          <TabsTrigger value="schema" className="flex items-center gap-2">
            <FileText className="h-4 w-4" />
            Schema
          </TabsTrigger>
          <TabsTrigger value="metadata" className="flex items-center gap-2">
            <Database className="h-4 w-4" />
            Metadata
          </TabsTrigger>
          <TabsTrigger value="snapshots" className="flex items-center gap-2">
            <Clock className="h-4 w-4" />
            Snapshots ({info.snapshot_count})
          </TabsTrigger>
        </TabsList>

        <TabsContent value="schema">
          <div className="mb-4">
            <h4 className="text-sm font-medium text-muted-foreground mb-2">Table Path</h4>
            <div className="flex items-center gap-2">
              <button
                onClick={handleCopyPath}
                className="p-2 hover:bg-accent rounded-md transition-colors"
                title={copied ? "Copied!" : "Copy to clipboard"}
              >
                {copied ? (
                  <Check className="h-4 w-4 text-green-500" />
                ) : (
                  <Copy className="h-4 w-4 text-muted-foreground" />
                )}
              </button>
              <code className="flex-1 px-3 py-2 bg-muted rounded-md font-mono text-sm">
                {tablePath}
              </code>
            </div>
          </div>

          {/* Schema Evolution Toolbar */}
          <div className="flex items-center gap-2 mb-4">
            <TooltipProvider>
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setAddColumnOpen(true)}
                  >
                    <Plus className="h-4 w-4 mr-1" />
                    Add Column
                  </Button>
                </TooltipTrigger>
                <TooltipContent>Add a new column to the table</TooltipContent>
              </Tooltip>
            </TooltipProvider>

            <TooltipProvider>
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setSchemaHistoryOpen(true)}
                  >
                    <History className="h-4 w-4 mr-1" />
                    History
                  </Button>
                </TooltipTrigger>
                <TooltipContent>View schema version history</TooltipContent>
              </Tooltip>
            </TooltipProvider>

            <div className="flex-1" />

            <TooltipProvider>
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setUpdateRowsOpen(true)}
                  >
                    <Edit className="h-4 w-4 mr-1" />
                    Update Rows
                  </Button>
                </TooltipTrigger>
                <TooltipContent>Update column values for matching rows</TooltipContent>
              </Tooltip>
            </TooltipProvider>

            <TooltipProvider>
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setDeleteRowsOpen(true)}
                  >
                    <Trash2 className="h-4 w-4 mr-1" />
                    Delete Rows
                  </Button>
                </TooltipTrigger>
                <TooltipContent>Delete rows matching a filter</TooltipContent>
              </Tooltip>
            </TooltipProvider>
          </div>

          <div className="border rounded-md overflow-hidden">
            <table className="w-full text-sm">
              <thead className="bg-muted">
                <tr>
                  <th className="px-4 py-2 text-left font-medium">ID</th>
                  <th className="px-4 py-2 text-left font-medium">Column</th>
                  <th className="px-4 py-2 text-left font-medium">Type</th>
                  <th className="px-4 py-2 text-left font-medium">Nullable</th>
                  <th className="px-4 py-2 text-right font-medium">Actions</th>
                </tr>
              </thead>
              <tbody>
                {schema.map((field) => (
                  <tr key={field.field_id} className="border-t group hover:bg-accent/30">
                    <td className="px-4 py-2 text-muted-foreground">{field.field_id}</td>
                    <td className="px-4 py-2 font-mono">{field.name}</td>
                    <td className="px-4 py-2">
                      <Badge variant="secondary">{field.type}</Badge>
                    </td>
                    <td className="px-4 py-2">
                      {field.nullable ? (
                        <Badge variant="outline">Yes</Badge>
                      ) : (
                        <Badge variant="default">No</Badge>
                      )}
                    </td>
                    <td className="px-4 py-2 text-right">
                      <div className="flex items-center justify-end gap-1 opacity-0 group-hover:opacity-100 transition-opacity">
                        <TooltipProvider>
                          <Tooltip>
                            <TooltipTrigger asChild>
                              <Button
                                variant="ghost"
                                size="icon"
                                className="h-7 w-7"
                                onClick={() => handleEditColumn(field)}
                                aria-label="Edit column"
                              >
                                <Edit className="h-3.5 w-3.5" />
                              </Button>
                            </TooltipTrigger>
                            <TooltipContent>Edit column</TooltipContent>
                          </Tooltip>
                        </TooltipProvider>
                        <TooltipProvider>
                          <Tooltip>
                            <TooltipTrigger asChild>
                              <Button
                                variant="ghost"
                                size="icon"
                                className="h-7 w-7 text-destructive hover:text-destructive"
                                onClick={() => handleDropColumn(field)}
                                aria-label="Drop column"
                              >
                                <Trash2 className="h-3.5 w-3.5" />
                              </Button>
                            </TooltipTrigger>
                            <TooltipContent>Drop column</TooltipContent>
                          </Tooltip>
                        </TooltipProvider>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </TabsContent>

      <TabsContent value="metadata">
        <div className="space-y-6">
          <div className="grid grid-cols-2 gap-4">
            <Card>
              <CardContent className="pt-6">
                <div className="text-sm font-mono truncate">{info.current_snapshot_id || "N/A"}</div>
                <div className="text-sm text-muted-foreground">Current Snapshot</div>
              </CardContent>
            </Card>
            <Card>
              <CardContent className="pt-6">
                <div className="text-sm">{formatTimestamp(info.last_updated_ms)}</div>
                <div className="text-sm text-muted-foreground">Last Updated</div>
              </CardContent>
            </Card>
          </div>

          <div>
            <h4 className="font-medium mb-3">Location</h4>
            <div className="p-3 bg-muted rounded-md font-mono text-xs break-all">
              {info.location}
            </div>
          </div>

          <div>
            <h4 className="font-medium mb-3">Partitioning</h4>
            {partitionSpec?.is_partitioned ? (
              <div className="border rounded-md overflow-hidden">
                <table className="w-full text-sm">
                  <thead className="bg-muted">
                    <tr>
                      <th className="px-4 py-2 text-left font-medium">Source Column</th>
                      <th className="px-4 py-2 text-left font-medium">Transform</th>
                      <th className="px-4 py-2 text-left font-medium">Arg</th>
                      <th className="px-4 py-2 text-left font-medium">Name</th>
                    </tr>
                  </thead>
                  <tbody>
                    {partitionSpec.partition_spec.map((field, idx) => (
                      <tr key={idx} className="border-t">
                        <td className="px-4 py-2 font-mono">{field.source_column}</td>
                        <td className="px-4 py-2">
                          <Badge variant="secondary">{field.transform}</Badge>
                        </td>
                        <td className="px-4 py-2 font-mono">
                          {field.transform_arg ?? "\u2014"}
                        </td>
                        <td className="px-4 py-2 font-mono text-muted-foreground">
                          {field.name}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <Badge variant="outline">Not Partitioned</Badge>
            )}
          </div>

          <div>
            <h4 className="font-medium mb-3">Properties</h4>
            <div className="space-y-2 text-sm">
              {Object.entries(info.properties).length > 0 ? (
                Object.entries(info.properties).map(([key, value]) => (
                  <div key={key} className="flex gap-2">
                    <span className="text-muted-foreground min-w-32">{key}:</span>
                    <span className="font-mono break-all">{value}</span>
                  </div>
                ))
              ) : (
                <div className="text-muted-foreground">No properties</div>
              )}
            </div>
          </div>
        </div>
      </TabsContent>

      <TabsContent value="snapshots">
        {/* Time Travel and Rollback Buttons */}
        <div className="flex justify-end gap-2 mb-4">
          {info.snapshots.length > 0 && (
            <TooltipProvider>
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setTimeTravelOpen(true)}
                  >
                    <History className="h-4 w-4 mr-1" />
                    Time Travel
                  </Button>
                </TooltipTrigger>
                <TooltipContent>View data at a historical snapshot</TooltipContent>
              </Tooltip>
            </TooltipProvider>
          )}
          {info.snapshots.length > 1 && (
            <TooltipProvider>
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setRollbackOpen(true)}
                  >
                    <RotateCcw className="h-4 w-4 mr-1" />
                    Rollback
                  </Button>
                </TooltipTrigger>
                <TooltipContent>Rollback to a previous snapshot</TooltipContent>
              </Tooltip>
            </TooltipProvider>
          )}
        </div>

        <div className="border rounded-md overflow-hidden">
          <table className="w-full text-sm">
            <thead className="bg-muted">
              <tr>
                <th className="px-4 py-2 text-left font-medium">Snapshot ID</th>
                <th className="px-4 py-2 text-left font-medium">Timestamp</th>
                <th className="px-4 py-2 text-left font-medium">Operation</th>
                <th className="px-4 py-2 text-left font-medium">Records</th>
                <th className="px-4 py-2 text-left font-medium">Size</th>
              </tr>
            </thead>
            <tbody>
              {info.snapshots.map((snapshot) => (
                <tr
                  key={snapshot.snapshot_id}
                  className={`border-t ${
                    snapshot.snapshot_id === info.current_snapshot_id ? "bg-primary/5" : ""
                  }`}
                >
                  <td className="px-4 py-2 font-mono text-xs">
                    {snapshot.snapshot_id}
                    {snapshot.snapshot_id === info.current_snapshot_id && (
                      <Badge variant="default" className="ml-2">Current</Badge>
                    )}
                  </td>
                  <td className="px-4 py-2 text-xs">{formatTimestamp(snapshot.timestamp_ms)}</td>
                  <td className="px-4 py-2">
                    <Badge variant="outline">{snapshot.operation || "unknown"}</Badge>
                  </td>
                  <td className="px-4 py-2 font-mono text-xs">
                    {snapshot.summary["total-records"] || "N/A"}
                  </td>
                  <td className="px-4 py-2 font-mono text-xs">
                    {formatBytes(snapshot.summary["total-files-size"])}
                  </td>
                </tr>
              ))}
              {info.snapshots.length === 0 && (
                <tr>
                  <td colSpan={5} className="px-4 py-8 text-center text-muted-foreground">
                    No snapshots available
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </TabsContent>
    </Tabs>

    {/* Schema Evolution Dialogs */}
    <AddColumnDialog
      open={addColumnOpen}
      onOpenChange={setAddColumnOpen}
      namespace={namespace}
      tableName={tableName}
      existingColumns={schema}
      onSuccess={handleSchemaUpdate}
    />

    <EditColumnDialog
      open={editColumnOpen}
      onOpenChange={setEditColumnOpen}
      namespace={namespace}
      tableName={tableName}
      column={selectedColumn}
      existingColumns={schema}
      onSuccess={handleSchemaUpdate}
    />

    <DropColumnDialog
      open={dropColumnOpen}
      onOpenChange={setDropColumnOpen}
      namespace={namespace}
      tableName={tableName}
      column={selectedColumn}
      onSuccess={handleSchemaUpdate}
    />

    <SchemaHistoryDialog
      open={schemaHistoryOpen}
      onOpenChange={setSchemaHistoryOpen}
      namespace={namespace}
      tableName={tableName}
    />

    {/* Row Operations Dialogs */}
    <DeleteRowsDialog
      open={deleteRowsOpen}
      onOpenChange={setDeleteRowsOpen}
      namespace={namespace}
      tableName={tableName}
      columns={schema}
      onSuccess={handleRowOperationSuccess}
    />

    <UpdateRowsDialog
      open={updateRowsOpen}
      onOpenChange={setUpdateRowsOpen}
      namespace={namespace}
      tableName={tableName}
      columns={schema}
      onSuccess={handleRowOperationSuccess}
    />

    <RollbackDialog
      open={rollbackOpen}
      onOpenChange={setRollbackOpen}
      namespace={namespace}
      tableName={tableName}
      currentSnapshotId={info.current_snapshot_id}
      snapshots={info.snapshots as SnapshotInfo[]}
      onSuccess={handleRowOperationSuccess}
    />

    <TimeTravelViewer
      open={timeTravelOpen}
      onOpenChange={setTimeTravelOpen}
      catalog={catalogName}
      namespace={namespaceName}
      tableName={tableName}
      currentSnapshotId={info.current_snapshot_id}
      snapshots={info.snapshots as SnapshotInfo[]}
    />

    {canReadPolicies && (
      <div className="mt-6">
        <NodePoliciesSection
          policies={policies}
          catalogName={catalogName}
          namespaceName={namespaceName}
          tableName={tableName}
          canCreatePolicy={canWritePolicies}
        />
      </div>
    )}
  </>
  );
}
