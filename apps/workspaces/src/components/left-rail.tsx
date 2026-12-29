"use client";

import { type ReactNode } from "react";
import { Card, CardContent } from "@catalyst/ui";

/**
 * Left-rail building blocks for the Foundry 2-column layout.
 *
 * The rail is the narrow column: page info, navigation, and observability.
 * Everything here is intentionally compact and vertical — the wide main
 * column carries the tiles.
 */

/** A titled block in the rail. */
export function RailSection({ title, icon, action, children }: {
  title?: string;
  icon?: ReactNode;
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="space-y-2">
      {title && (
        <div className="flex items-center gap-1.5 px-1">
          {icon && <span className="text-muted-foreground [&>svg]:h-3.5 [&>svg]:w-3.5">{icon}</span>}
          <h2 className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
            {title}
          </h2>
          {action && <span className="ml-auto">{action}</span>}
        </div>
      )}
      {children}
    </section>
  );
}

/** A vertical list of navigation links, each with an icon. */
export function RailNav({ items }: {
  items: Array<{ label: string; href: string; icon: ReactNode; active?: boolean; external?: boolean }>;
}) {
  return (
    <nav className="space-y-0.5">
      {items.map((it) => (
        <a
          key={it.href + it.label}
          href={it.href}
          {...(it.external ? { target: "_blank", rel: "noreferrer" } : {})}
          aria-current={it.active ? "page" : undefined}
          className={`flex items-center gap-2 rounded-md px-2 py-1.5 text-sm transition-colors ${
            it.active
              ? "bg-primary/10 text-primary font-medium"
              : "text-muted-foreground hover:text-foreground hover:bg-secondary/60"
          }`}
        >
          <span className="[&>svg]:h-4 [&>svg]:w-4 shrink-0">{it.icon}</span>
          <span className="truncate">{it.label}</span>
        </a>
      ))}
    </nav>
  );
}

/** A compact label/value stat row for observability blocks in the rail. */
export function RailStat({ label, value, icon, hint }: {
  label: string;
  value: ReactNode;
  icon?: ReactNode;
  hint?: ReactNode;
}) {
  return (
    <div className="flex items-center gap-2 rounded-md px-2 py-1.5">
      {icon && <span className="text-muted-foreground [&>svg]:h-4 [&>svg]:w-4 shrink-0">{icon}</span>}
      <span className="text-sm text-muted-foreground truncate">{label}</span>
      <span className="ml-auto text-sm font-medium tabular-nums text-right">{value}</span>
      {hint}
    </div>
  );
}

/** A framed card wrapper for a rail block (e.g. an observability panel). */
export function RailCard({ children, className = "" }: { children: ReactNode; className?: string }) {
  return (
    <Card className="py-2 gap-0">
      <CardContent className={`px-2 ${className}`}>{children}</CardContent>
    </Card>
  );
}
