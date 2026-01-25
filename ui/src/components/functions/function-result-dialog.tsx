"use client";

import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { AlertCircle, CheckCircle2, Clock, Rows } from "lucide-react";
import type { FunctionInvokeResponse } from "@/types/functions";

interface FunctionResultDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  result: FunctionInvokeResponse | null;
  functionName?: string;
}

export function FunctionResultDialog({
  open,
  onOpenChange,
  result,
  functionName,
}: FunctionResultDialogProps) {
  if (!result) return null;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-4xl max-h-[80vh] flex flex-col">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            {result.success ? (
              <CheckCircle2 className="h-5 w-5 text-green-500" />
            ) : (
              <AlertCircle className="h-5 w-5 text-red-500" />
            )}
            {functionName ? `${functionName}()` : "Function"} Result
          </DialogTitle>
        </DialogHeader>

        <div className="flex-1 min-h-0 flex flex-col gap-4">
          {/* Stats bar */}
          <div className="flex items-center gap-4 text-sm">
            <Badge
              variant={result.success ? "default" : "destructive"}
              className="gap-1"
            >
              {result.success ? "Success" : "Error"}
            </Badge>
            <Badge variant="outline" className="gap-1">
              <span className="capitalize">{result.result_type}</span>
            </Badge>
            <span className="flex items-center gap-1 text-muted-foreground">
              <Clock className="h-3 w-3" />
              {result.execution_time_ms}ms
            </span>
            {result.row_count != null && (
              <span className="flex items-center gap-1 text-muted-foreground">
                <Rows className="h-3 w-3" />
                {result.row_count.toLocaleString()} rows
              </span>
            )}
          </div>

          {/* Error message */}
          {result.error && (
            <div className="p-4 bg-destructive/10 border border-destructive/20 rounded-lg">
              <pre className="text-sm text-destructive whitespace-pre-wrap font-mono">
                {result.error}
              </pre>
            </div>
          )}

          {/* Warnings */}
          {result.warnings && result.warnings.length > 0 && (
            <div className="p-3 bg-yellow-500/10 border border-yellow-500/20 rounded-lg">
              <p className="text-sm font-medium text-yellow-700 dark:text-yellow-400 mb-1">
                Warnings
              </p>
              <ul className="text-sm text-yellow-600 dark:text-yellow-500 list-disc list-inside">
                {result.warnings.map((warning, i) => (
                  <li key={i}>{warning}</li>
                ))}
              </ul>
            </div>
          )}

          {/* Result data */}
          {result.success && result.data !== undefined && (
            <div className="flex-1 min-h-0 border rounded-lg overflow-hidden">
              {result.result_type === "dataframe" && result.schema ? (
                <DataFrameResult
                  data={result.data as Record<string, unknown[]>}
                  schema={result.schema}
                />
              ) : (
                <ScalarResult data={result.data} />
              )}
            </div>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}

function DataFrameResult({
  data,
  schema,
}: {
  data: Record<string, unknown[]>;
  schema: Array<{ name: string; type: string }>;
}) {
  const columns = schema.map((s) => s.name);
  const rowCount = columns.length > 0 ? (data[columns[0]] || []).length : 0;

  return (
    <ScrollArea className="h-full">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead className="w-10 text-center">#</TableHead>
            {schema.map((col) => (
              <TableHead key={col.name}>
                <div className="flex flex-col">
                  <span className="font-medium">{col.name}</span>
                  <span className="text-[10px] font-normal text-muted-foreground">
                    {col.type}
                  </span>
                </div>
              </TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          {Array.from({ length: Math.min(rowCount, 100) }).map((_, rowIdx) => (
            <TableRow key={rowIdx}>
              <TableCell className="text-center text-muted-foreground text-xs">
                {rowIdx + 1}
              </TableCell>
              {columns.map((col) => (
                <TableCell key={col} className="font-mono text-xs">
                  {formatCellValue(data[col]?.[rowIdx])}
                </TableCell>
              ))}
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {rowCount > 100 && (
        <div className="p-2 text-center text-sm text-muted-foreground border-t">
          Showing first 100 of {rowCount.toLocaleString()} rows
        </div>
      )}
    </ScrollArea>
  );
}

function ScalarResult({ data }: { data: unknown }) {
  return (
    <ScrollArea className="h-full p-4">
      <pre className="font-mono text-sm whitespace-pre-wrap">
        {typeof data === "object"
          ? JSON.stringify(data, null, 2)
          : String(data)}
      </pre>
    </ScrollArea>
  );
}

function formatCellValue(value: unknown): string {
  if (value === null || value === undefined) {
    return "null";
  }
  if (typeof value === "object") {
    return JSON.stringify(value);
  }
  return String(value);
}
