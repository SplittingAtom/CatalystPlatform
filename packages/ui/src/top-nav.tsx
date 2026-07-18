import type { ReactNode } from "react";
import { cn } from "./lib/cn";

export interface TopNavItem {
  label: string;
  href: string;
  icon?: ReactNode;
  active?: boolean;
}

export interface TopNavProps {
  /** Brand slot (logo / app menu), leftmost. */
  brand: ReactNode;
  items?: TopNavItem[];
  /** Right-aligned slot (status, user menu, theme toggle). */
  right?: ReactNode;
  className?: string;
}

/**
 * Horizontal top navigation row for AppShell headers. Items render as
 * plain anchors; wrap or replace with a framework Link where client-side
 * navigation is needed.
 */
export function TopNav({ brand, items = [], right, className }: TopNavProps) {
  return (
    <div className={cn("px-4 py-2 flex items-center justify-between gap-4 overflow-x-auto", className)}>
      <div className="flex items-center gap-4 min-w-0">
        {brand}
        {items.length > 0 && (
          <nav className="flex items-center gap-1">
            {items.map((item) => (
              <a
                key={item.href}
                href={item.href}
                aria-current={item.active ? "page" : undefined}
                className={cn(
                  "px-3 py-1.5 rounded-md text-sm font-medium transition-colors flex items-center gap-2",
                  item.active
                    ? "bg-secondary text-foreground"
                    : "text-muted-foreground hover:text-foreground hover:bg-secondary/50"
                )}
              >
                {item.icon}
                {item.label}
              </a>
            ))}
          </nav>
        )}
      </div>
      {right && <div className="flex items-center gap-2 min-w-0">{right}</div>}
    </div>
  );
}
