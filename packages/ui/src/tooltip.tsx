import { type ReactNode } from "react";

export type TooltipAlign = "center" | "left" | "right";

export type TooltipSide = "top" | "bottom";

export interface TooltipProps {
  /** Text shown in the bubble. Empty label renders children with no tooltip. */
  label: string;
  /** Which edge of the trigger the bubble anchors to (default center). */
  align?: TooltipAlign;
  /** Which side of the trigger the bubble appears on (default top). */
  side?: TooltipSide;
  children: ReactNode;
}

const ALIGN_CLASSES: Record<TooltipAlign, string> = {
  center: "left-1/2 -translate-x-1/2",
  left: "left-0",
  right: "right-0",
};

const SIDE_CLASSES: Record<TooltipSide, string> = {
  top: "bottom-full mb-1.5",
  bottom: "top-full mt-1.5",
};

/**
 * CSS-only tooltip: instant, styled, and works on disabled buttons (the
 * wrapper span receives the hover, not the button). Shows beside the trigger
 * after a short delay; also appears on keyboard focus.
 */
export function Tooltip({ label, align = "center", side = "top", children }: TooltipProps) {
  if (!label) return <>{children}</>;
  return (
    <span className="relative inline-flex group/tooltip">
      {children}
      <span role="tooltip"
        className={`pointer-events-none absolute z-30 whitespace-nowrap rounded-md border bg-popover text-popover-foreground px-2 py-1 text-xs shadow-md opacity-0 transition-opacity duration-100 group-hover/tooltip:opacity-100 group-hover/tooltip:delay-200 group-focus-within/tooltip:opacity-100 ${SIDE_CLASSES[side]} ${ALIGN_CLASSES[align]}`}>
        {label}
      </span>
    </span>
  );
}
