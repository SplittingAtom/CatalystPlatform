import { cn } from "./lib/cn";

export type StatusDotStatus = "success" | "warning" | "error" | "info" | "neutral";

export interface StatusDotProps {
  status: StatusDotStatus;
  /** Animate to signal live/ongoing activity. */
  pulse?: boolean;
  /** Accessible label; omit for purely decorative dots. */
  label?: string;
  size?: "sm" | "md";
  className?: string;
}

const STATUS_CLASSES: Record<StatusDotStatus, string> = {
  success: "bg-status-success",
  warning: "bg-status-warning",
  error: "bg-status-error",
  info: "bg-status-info",
  neutral: "bg-muted-foreground",
};

export function StatusDot({ status, pulse, label, size = "sm", className }: StatusDotProps) {
  return (
    <span
      role={label ? "status" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
      className={cn(
        "inline-block rounded-full flex-shrink-0",
        size === "sm" ? "h-2 w-2" : "h-2.5 w-2.5",
        STATUS_CLASSES[status],
        pulse && "animate-pulse",
        className
      )}
    />
  );
}
