import type { ReactNode } from "react";
import { cn } from "./lib/cn";

export interface TileProps {
  title: ReactNode;
  /** Headline metric / value. */
  value?: ReactNode;
  /** Small icon shown opposite the title. */
  icon?: ReactNode;
  /** Fine print under the value (deltas, counts, hints). */
  footer?: ReactNode;
  /** Extra content (sparklines, progress bars). */
  children?: ReactNode;
  className?: string;
}

/**
 * Metric tile chrome for dashboards and landing-page cluster tiles.
 */
export function Tile({ title, value, icon, footer, children, className }: TileProps) {
  return (
    <div className={cn("glow-hover rounded-lg border bg-card text-card-foreground p-4 flex flex-col gap-1", className)}>
      <div className="flex items-center justify-between gap-2">
        <span className="text-sm text-muted-foreground truncate">{title}</span>
        {icon && <span className="text-muted-foreground [&>svg]:h-4 [&>svg]:w-4">{icon}</span>}
      </div>
      {value !== undefined && <div className="text-2xl font-semibold tracking-tight">{value}</div>}
      {children}
      {footer && <div className="text-xs text-muted-foreground">{footer}</div>}
    </div>
  );
}
