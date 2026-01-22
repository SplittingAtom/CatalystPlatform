"use client";

import { cn } from "@/lib/utils";
import type { JobStatus, ExecutionStatus } from "@/types/scheduler";

interface JobStatusBadgeProps {
  status: JobStatus;
  size?: "sm" | "md";
}

export function JobStatusBadge({ status, size = "md" }: JobStatusBadgeProps) {
  const colors: Record<JobStatus, string> = {
    enabled: "bg-green-500/20 text-green-700 dark:text-green-400 border-green-500/30",
    paused: "bg-yellow-500/20 text-yellow-700 dark:text-yellow-400 border-yellow-500/30",
    disabled: "bg-gray-500/20 text-gray-700 dark:text-gray-400 border-gray-500/30",
  };

  const labels: Record<JobStatus, string> = {
    enabled: "Enabled",
    paused: "Paused",
    disabled: "Disabled",
  };

  return (
    <span
      className={cn(
        "inline-flex items-center rounded-full border font-medium",
        colors[status],
        size === "sm" ? "px-2 py-0.5 text-xs" : "px-2.5 py-1 text-sm"
      )}
    >
      <span
        className={cn(
          "mr-1.5 rounded-full",
          status === "enabled" && "bg-green-500",
          status === "paused" && "bg-yellow-500",
          status === "disabled" && "bg-gray-500",
          size === "sm" ? "h-1.5 w-1.5" : "h-2 w-2"
        )}
      />
      {labels[status]}
    </span>
  );
}

interface ExecutionStatusBadgeProps {
  status: ExecutionStatus;
  size?: "sm" | "md";
}

export function ExecutionStatusBadge({ status, size = "md" }: ExecutionStatusBadgeProps) {
  const colors: Record<ExecutionStatus, string> = {
    pending: "bg-yellow-500/20 text-yellow-700 dark:text-yellow-400 border-yellow-500/30",
    running: "bg-blue-500/20 text-blue-700 dark:text-blue-400 border-blue-500/30",
    success: "bg-green-500/20 text-green-700 dark:text-green-400 border-green-500/30",
    failed: "bg-red-500/20 text-red-700 dark:text-red-400 border-red-500/30",
    cancelled: "bg-gray-500/20 text-gray-700 dark:text-gray-400 border-gray-500/30",
    timeout: "bg-orange-500/20 text-orange-700 dark:text-orange-400 border-orange-500/30",
  };

  const labels: Record<ExecutionStatus, string> = {
    pending: "Pending",
    running: "Running",
    success: "Success",
    failed: "Failed",
    cancelled: "Cancelled",
    timeout: "Timeout",
  };

  const dotColors: Record<ExecutionStatus, string> = {
    pending: "bg-yellow-500",
    running: "bg-blue-500 animate-pulse",
    success: "bg-green-500",
    failed: "bg-red-500",
    cancelled: "bg-gray-500",
    timeout: "bg-orange-500",
  };

  return (
    <span
      className={cn(
        "inline-flex items-center rounded-full border font-medium",
        colors[status],
        size === "sm" ? "px-2 py-0.5 text-xs" : "px-2.5 py-1 text-sm"
      )}
    >
      <span
        className={cn(
          "mr-1.5 rounded-full",
          dotColors[status],
          size === "sm" ? "h-1.5 w-1.5" : "h-2 w-2"
        )}
      />
      {labels[status]}
    </span>
  );
}
