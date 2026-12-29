import type { ComponentProps } from "react";
import { cn } from "./lib/cn";

/**
 * Catalyst panel surface (shadcn Card, Rehoboam variant). The one source of
 * truth for tiles, panels and panes across the Data Lake and Foundry: token
 * border, `bg-card`, and the soft primary hover-glow. CAT-316.
 */
export const CARD_HOVER =
  "transition-[border-color,box-shadow] duration-300 hover:border-primary/20 hover:shadow-[0_0_20px_var(--glow-color)]";

export function Card({ className, ...props }: ComponentProps<"div">) {
  return (
    <div
      data-slot="card"
      className={cn(
        "bg-card text-card-foreground flex flex-col gap-6 rounded-lg border border-border py-6",
        CARD_HOVER,
        className
      )}
      {...props}
    />
  );
}

export function CardHeader({ className, ...props }: ComponentProps<"div">) {
  return (
    <div
      data-slot="card-header"
      className={cn(
        "@container/card-header grid auto-rows-min grid-rows-[auto_auto] items-start gap-2 px-6 has-data-[slot=card-action]:grid-cols-[1fr_auto] [.border-b]:pb-6",
        className
      )}
      {...props}
    />
  );
}

export type CardTitleTag = "div" | "h1" | "h2" | "h3" | "h4" | "h5" | "h6";

/**
 * Card heading. Renders a `div` by default (as Catalyst's shadcn CardTitle);
 * pass `as="h2"` etc. to keep a page's heading outline. Preflight resets
 * heading styles, so the look is identical either way.
 */
export function CardTitle({
  as: Tag = "div",
  className,
  ...props
}: ComponentProps<"div"> & { as?: CardTitleTag }) {
  return (
    <Tag
      data-slot="card-title"
      className={cn("leading-none font-semibold tracking-wide", className)}
      {...props}
    />
  );
}

export function CardDescription({ className, ...props }: ComponentProps<"div">) {
  return (
    <div
      data-slot="card-description"
      className={cn("text-muted-foreground text-sm", className)}
      {...props}
    />
  );
}

export function CardAction({ className, ...props }: ComponentProps<"div">) {
  return (
    <div
      data-slot="card-action"
      className={cn("col-start-2 row-span-2 row-start-1 self-start justify-self-end", className)}
      {...props}
    />
  );
}

export function CardContent({ className, ...props }: ComponentProps<"div">) {
  return <div data-slot="card-content" className={cn("px-6", className)} {...props} />;
}

export function CardFooter({ className, ...props }: ComponentProps<"div">) {
  return (
    <div
      data-slot="card-footer"
      className={cn("flex items-center px-6 [.border-t]:pt-6", className)}
      {...props}
    />
  );
}

/**
 * Modal chrome for hand-built dialogs, matching Catalyst's Radix
 * DialogOverlay / DialogContent: dimmed + blurred backdrop, card surface with
 * a static glow (dialogs do not hover-glow). Compose with layout classes:
 * `cn(DIALOG_OVERLAY, "flex items-center justify-center p-4")`. CAT-317.
 */
export const DIALOG_OVERLAY = "fixed inset-0 z-50 bg-black/60 backdrop-blur-sm";
export const DIALOG_SURFACE =
  "bg-card text-card-foreground rounded-lg border border-border shadow-[0_0_40px_var(--glow-color)]";
