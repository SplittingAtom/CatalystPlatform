"use client";

import { cn } from "@/lib/utils";
import type { KernelStatus, KernelState } from "@/types/notebook";

interface KernelStatusIndicatorProps {
  status: KernelStatus;
  className?: string;
}

function getStatusConfig(state: KernelState): {
  color: string;
  label: string;
  pulse: boolean;
} {
  switch (state) {
    case "idle":
      return { color: "bg-green-500", label: "Ready", pulse: false };
    case "busy":
      return { color: "bg-amber-500", label: "Running", pulse: true };
    case "starting":
      return { color: "bg-blue-500", label: "Starting", pulse: true };
    case "error":
      return { color: "bg-red-500", label: "Error", pulse: false };
    case "disconnected":
      return { color: "bg-gray-500", label: "Disconnected", pulse: false };
    default:
      return { color: "bg-gray-500", label: "Unknown", pulse: false };
  }
}

export function KernelStatusIndicator({
  status,
  className,
}: KernelStatusIndicatorProps) {
  const config = getStatusConfig(status.state);

  return (
    <div className={cn("flex items-center gap-2 text-sm", className)}>
      <div className="relative">
        <div className={cn("h-2 w-2 rounded-full", config.color)} />
        {config.pulse && (
          <div
            className={cn(
              "absolute inset-0 h-2 w-2 rounded-full animate-ping",
              config.color,
              "opacity-75"
            )}
          />
        )}
      </div>
      <span className="text-muted-foreground">
        {config.label}
        {status.execution_count > 0 && ` [${status.execution_count}]`}
      </span>
    </div>
  );
}
