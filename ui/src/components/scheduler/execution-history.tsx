"use client";

import { useState } from "react";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Button } from "@/components/ui/button";
import { ExecutionStatusBadge } from "./job-status-badge";
import { ExecutionDetailDialog } from "./execution-detail-dialog";
import { Eye, XCircle, Clock, Calendar, User } from "lucide-react";
import type { JobExecution } from "@/types/scheduler";

interface ExecutionHistoryProps {
  executions: JobExecution[];
  showJobName?: boolean;
  onCancel?: (executionId: string) => Promise<void>;
  onRefresh?: () => void;
}

export function ExecutionHistory({
  executions,
  showJobName = false,
  onCancel,
  onRefresh,
}: ExecutionHistoryProps) {
  const [selectedExecution, setSelectedExecution] = useState<JobExecution | null>(
    null
  );
  const [cancellingId, setCancellingId] = useState<string | null>(null);

  const handleCancel = async (executionId: string) => {
    if (!onCancel) return;
    setCancellingId(executionId);
    try {
      await onCancel(executionId);
      onRefresh?.();
    } finally {
      setCancellingId(null);
    }
  };

  const formatDuration = (ms: number | null) => {
    if (ms === null) return "-";
    if (ms < 1000) return `${ms}ms`;
    if (ms < 60000) return `${(ms / 1000).toFixed(1)}s`;
    return `${(ms / 60000).toFixed(1)}m`;
  };

  const formatDate = (dateString: string | null) => {
    if (!dateString) return "-";
    const date = new Date(dateString);
    return date.toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  };

  if (executions.length === 0) {
    return (
      <div className="text-center py-8 text-muted-foreground">
        <Clock className="h-12 w-12 mx-auto mb-2 opacity-50" />
        <p>No executions yet</p>
      </div>
    );
  }

  return (
    <>
      <div className="overflow-x-auto rounded-md border">
        <Table className="min-w-[600px]">
          <TableHeader>
            <TableRow>
              {showJobName && <TableHead>Job</TableHead>}
              <TableHead>Status</TableHead>
              <TableHead>Trigger</TableHead>
              <TableHead>Started</TableHead>
              <TableHead>Duration</TableHead>
              <TableHead>Triggered By</TableHead>
              <TableHead className="w-[100px]">Actions</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {executions.map((execution) => (
              <TableRow key={execution.id}>
                {showJobName && (
                  <TableCell className="font-medium">
                    {execution.job_name || "-"}
                  </TableCell>
                )}
                <TableCell>
                  <ExecutionStatusBadge status={execution.status} size="sm" />
                </TableCell>
                <TableCell className="text-sm text-muted-foreground capitalize">
                  {execution.trigger_type}
                </TableCell>
                <TableCell className="text-sm">
                  <div className="flex items-center gap-1 text-muted-foreground">
                    <Calendar className="h-3 w-3" />
                    {formatDate(execution.started_at)}
                  </div>
                </TableCell>
                <TableCell className="text-sm font-mono">
                  {formatDuration(execution.duration_ms)}
                </TableCell>
                <TableCell className="text-sm text-muted-foreground">
                  {execution.triggered_by_name ? (
                    <div className="flex items-center gap-1">
                      <User className="h-3 w-3" />
                      {execution.triggered_by_name}
                    </div>
                  ) : (
                    <span className="text-muted-foreground/50">System</span>
                  )}
                </TableCell>
                <TableCell>
                  <div className="flex items-center gap-1">
                    <Button
                      variant="ghost"
                      size="icon"
                      className="h-8 w-8"
                      onClick={() => setSelectedExecution(execution)}
                      aria-label="View execution details"
                    >
                      <Eye className="h-4 w-4" />
                    </Button>
                    {(execution.status === "pending" ||
                      execution.status === "running") &&
                      onCancel && (
                        <Button
                          variant="ghost"
                          size="icon"
                          className="h-8 w-8 text-red-600 hover:text-red-700"
                          onClick={() => handleCancel(execution.id)}
                          disabled={cancellingId === execution.id}
                          aria-label="Cancel execution"
                        >
                          <XCircle className="h-4 w-4" />
                        </Button>
                      )}
                  </div>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>

      <ExecutionDetailDialog
        execution={selectedExecution}
        open={!!selectedExecution}
        onOpenChange={(open) => !open && setSelectedExecution(null)}
      />
    </>
  );
}
