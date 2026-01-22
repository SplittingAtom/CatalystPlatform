"use client";

import { Badge } from "@/components/ui/badge";
import type { ReactorStatus, WorkloadStatus } from "@/types/reactor";

interface ReactorStatusBadgeProps {
  status: ReactorStatus;
  size?: "sm" | "md";
}

const REACTOR_STATUS_COLORS: Record<ReactorStatus, string> = {
  active: "bg-green-100 text-green-700 dark:bg-green-900/30 dark:text-green-400",
  draining: "bg-yellow-100 text-yellow-700 dark:bg-yellow-900/30 dark:text-yellow-400",
  offline: "bg-gray-100 text-gray-700 dark:bg-gray-800/30 dark:text-gray-400",
  unhealthy: "bg-red-100 text-red-700 dark:bg-red-900/30 dark:text-red-400",
};

export function ReactorStatusBadge({ status, size = "md" }: ReactorStatusBadgeProps) {
  return (
    <Badge
      variant="outline"
      className={`${REACTOR_STATUS_COLORS[status]} border-0 capitalize ${
        size === "sm" ? "text-xs px-2 py-0" : ""
      }`}
    >
      {status}
    </Badge>
  );
}

interface WorkloadStatusBadgeProps {
  status: WorkloadStatus;
  size?: "sm" | "md";
}

const WORKLOAD_STATUS_COLORS: Record<WorkloadStatus, string> = {
  pending: "bg-gray-100 text-gray-700 dark:bg-gray-800/30 dark:text-gray-400",
  dispatched: "bg-blue-100 text-blue-700 dark:bg-blue-900/30 dark:text-blue-400",
  running: "bg-indigo-100 text-indigo-700 dark:bg-indigo-900/30 dark:text-indigo-400",
  success: "bg-green-100 text-green-700 dark:bg-green-900/30 dark:text-green-400",
  failed: "bg-red-100 text-red-700 dark:bg-red-900/30 dark:text-red-400",
  timeout: "bg-orange-100 text-orange-700 dark:bg-orange-900/30 dark:text-orange-400",
  cancelled: "bg-gray-100 text-gray-500 dark:bg-gray-800/30 dark:text-gray-500",
};

export function WorkloadStatusBadge({ status, size = "md" }: WorkloadStatusBadgeProps) {
  return (
    <Badge
      variant="outline"
      className={`${WORKLOAD_STATUS_COLORS[status]} border-0 capitalize ${
        size === "sm" ? "text-xs px-2 py-0" : ""
      }`}
    >
      {status}
    </Badge>
  );
}
