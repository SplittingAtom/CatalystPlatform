"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Progress } from "@/components/ui/progress";
import { WorkloadStatusBadge } from "./reactor-status-badge";
import {
  Loader2,
  Package,
  MoreVertical,
  Play,
  XCircle,
  RefreshCw,
  GitBranch,
  Upload,
  Search,
  Code,
} from "lucide-react";
import type { WorkloadSummary, WorkloadStatus } from "@/types/reactor";
import { ApiHintButton } from "@/components/shared/api-hint";

interface WorkloadListProps {
  workloads: WorkloadSummary[];
  loading: boolean;
  onDispatchWorkload: (workloadId: string) => Promise<void>;
  onCancelWorkload: (workloadId: string) => Promise<void>;
  onRetryWorkload: (workloadId: string) => Promise<void>;
}

const JOB_TYPE_ICONS: Record<string, typeof GitBranch> = {
  pipeline: GitBranch,
  ingestion: Upload,
  query: Search,
  script: Code,
};

function formatDuration(ms: number | null): string {
  if (!ms) return "-";
  if (ms < 1000) return `${ms}ms`;
  if (ms < 60000) return `${(ms / 1000).toFixed(1)}s`;
  return `${(ms / 60000).toFixed(1)}m`;
}

function formatCreatedAt(dateString: string): string {
  const date = new Date(dateString);
  const now = new Date();
  const diffMs = now.getTime() - date.getTime();
  const diffMins = Math.floor(diffMs / 60000);

  if (diffMins < 1) return "Just now";
  if (diffMins < 60) return `${diffMins}m ago`;
  const diffHours = Math.floor(diffMs / 3600000);
  if (diffHours < 24) return `${diffHours}h ago`;
  const diffDays = Math.floor(diffMs / 86400000);
  if (diffDays < 7) return `${diffDays}d ago`;
  return date.toLocaleDateString();
}

function WorkloadTableRow({
  workload,
  onDispatch,
  onCancel,
  onRetry,
}: {
  workload: WorkloadSummary;
  onDispatch: () => Promise<void>;
  onCancel: () => Promise<void>;
  onRetry: () => Promise<void>;
}) {
  const [isLoading, setIsLoading] = useState(false);
  const Icon = JOB_TYPE_ICONS[workload.job_type] || Package;

  const handleAction = async (action: () => Promise<void>) => {
    setIsLoading(true);
    try {
      await action();
    } finally {
      setIsLoading(false);
    }
  };

  const canDispatch = workload.status === "pending";
  const canCancel = ["pending", "dispatched", "running"].includes(workload.status);
  const canRetry = workload.status === "failed";

  return (
    <TableRow>
      {/* Workload ID & Type */}
      <TableCell>
        <div className="flex items-center gap-3">
          <div className="p-1.5 rounded-md bg-primary/10">
            <Icon className="h-4 w-4 text-primary" />
          </div>
          <div>
            <div className="font-mono text-sm">{workload.workload_id.slice(0, 8)}...</div>
            <div className="text-xs text-muted-foreground capitalize">
              {workload.job_type}
            </div>
          </div>
        </div>
      </TableCell>

      {/* Status */}
      <TableCell>
        <WorkloadStatusBadge status={workload.status} size="sm" />
      </TableCell>

      {/* Progress */}
      <TableCell>
        {["dispatched", "running"].includes(workload.status) ? (
          <div className="flex items-center gap-2 w-32">
            <Progress value={workload.progress_percent} className="h-2" />
            <span className="text-xs text-muted-foreground">
              {workload.progress_percent}%
            </span>
          </div>
        ) : workload.status === "success" ? (
          <span className="text-sm text-green-600 dark:text-green-400">Complete</span>
        ) : workload.status === "failed" ? (
          <span className="text-sm text-red-600 dark:text-red-400">Failed</span>
        ) : (
          <span className="text-sm text-muted-foreground">-</span>
        )}
      </TableCell>

      {/* Priority */}
      <TableCell>
        <span
          className={`text-sm capitalize ${
            workload.priority === "critical"
              ? "text-red-600 dark:text-red-400 font-medium"
              : workload.priority === "high"
              ? "text-orange-600 dark:text-orange-400"
              : "text-muted-foreground"
          }`}
        >
          {workload.priority}
        </span>
      </TableCell>

      {/* Reactor */}
      <TableCell className="text-sm text-muted-foreground">
        {workload.reactor_name || "-"}
      </TableCell>

      {/* Duration */}
      <TableCell className="text-sm text-muted-foreground">
        {formatDuration(workload.duration_ms)}
      </TableCell>

      {/* Created */}
      <TableCell className="text-sm text-muted-foreground">
        {formatCreatedAt(workload.created_at)}
      </TableCell>

      {/* Actions */}
      <TableCell>
        <div className="flex items-center gap-1">
        {canDispatch && (
          <ApiHintButton
            request={{
              method: "POST",
              path: `/reactors/workloads/${workload.workload_id}/dispatch`,
              description: "Dispatch workload",
            }}
          />
        )}
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="ghost" size="icon" className="h-8 w-8" aria-label="Workload actions">
              <MoreVertical className="h-4 w-4" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            {canDispatch && (
              <DropdownMenuItem
                onClick={() => handleAction(onDispatch)}
                disabled={isLoading}
              >
                <Play className="h-4 w-4 mr-2" />
                Dispatch
              </DropdownMenuItem>
            )}
            {canRetry && (
              <DropdownMenuItem
                onClick={() => handleAction(onRetry)}
                disabled={isLoading}
              >
                <RefreshCw className="h-4 w-4 mr-2" />
                Retry
              </DropdownMenuItem>
            )}
            {(canDispatch || canRetry) && canCancel && <DropdownMenuSeparator />}
            {canCancel && (
              <DropdownMenuItem
                className="text-red-600 focus:text-red-600"
                onClick={() => handleAction(onCancel)}
                disabled={isLoading}
              >
                <XCircle className="h-4 w-4 mr-2" />
                Cancel
              </DropdownMenuItem>
            )}
            {!canDispatch && !canCancel && !canRetry && (
              <DropdownMenuItem disabled>No actions available</DropdownMenuItem>
            )}
          </DropdownMenuContent>
        </DropdownMenu>
        </div>
      </TableCell>
    </TableRow>
  );
}

export function WorkloadList({
  workloads,
  loading,
  onDispatchWorkload,
  onCancelWorkload,
  onRetryWorkload,
}: WorkloadListProps) {
  if (loading) {
    return (
      <div className="flex items-center justify-center py-16">
        <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
      </div>
    );
  }

  if (workloads.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center py-16 text-muted-foreground">
        <Package className="h-16 w-16 mb-4 opacity-50" />
        <h3 className="text-lg font-medium">No workloads</h3>
        <p className="text-sm">Workloads will appear here when jobs are dispatched</p>
      </div>
    );
  }

  return (
    <div className="overflow-x-auto border rounded-lg">
      <Table className="min-w-[600px]">
        <TableHeader>
          <TableRow>
            <TableHead className="w-[200px]">Workload</TableHead>
            <TableHead className="w-[100px]">Status</TableHead>
            <TableHead className="w-[150px]">Progress</TableHead>
            <TableHead className="w-[80px]">Priority</TableHead>
            <TableHead className="w-[120px]">Reactor</TableHead>
            <TableHead className="w-[80px]">Duration</TableHead>
            <TableHead className="w-[100px]">Created</TableHead>
            <TableHead className="w-[60px]"></TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {workloads.map((workload) => (
            <WorkloadTableRow
              key={workload.id}
              workload={workload}
              onDispatch={() => onDispatchWorkload(workload.workload_id)}
              onCancel={() => onCancelWorkload(workload.workload_id)}
              onRetry={() => onRetryWorkload(workload.workload_id)}
            />
          ))}
        </TableBody>
      </Table>
    </div>
  );
}
