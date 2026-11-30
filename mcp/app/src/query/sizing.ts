import type { McpUiHostContext } from "@modelcontextprotocol/ext-apps";

/** Lake Query never goes below this inline height (px); query.css holds the same floor. */
export const INLINE_FLOOR_PX = 460;

/**
 * How Lake Query sizes itself from the host context.
 *
 * - fill: the host owns the frame's height (a fixed containerDimensions.height,
 *   fullscreen, or no size given), so the app fills it (100vh).
 * - fit: the frame grows with the app up to containerDimensions.maxHeight
 *   (Kobe's chat cards, 720px). Filling 100vh there would report the frame's
 *   own height back and pin it at the 460px floor, so instead the app sizes to
 *   its content, capped at maxHeight, and the results scroll inside the cap.
 */
export type FrameSizing = { mode: "fill" } | { mode: "fit"; maxHeight: number };

export function frameSizing(ctx: Partial<McpUiHostContext> | undefined): FrameSizing {
  if (!ctx || ctx.displayMode === "fullscreen") return { mode: "fill" };
  const dims = ctx.containerDimensions as { height?: unknown; maxHeight?: unknown } | undefined;
  if (typeof dims?.height === "number") return { mode: "fill" };
  const max = dims?.maxHeight;
  if (typeof max !== "number" || !Number.isFinite(max) || max <= 0) return { mode: "fill" };
  return { mode: "fit", maxHeight: Math.max(Math.round(max), INLINE_FLOOR_PX) };
}

/** Applies a sizing to the document root as data-sizing and --frame-max-height (read by query.css). */
export function applyFrameSizing(root: HTMLElement, sizing: FrameSizing): void {
  if (sizing.mode === "fit") {
    root.dataset["sizing"] = "fit";
    root.style.setProperty("--frame-max-height", `${sizing.maxHeight}px`);
  } else {
    delete root.dataset["sizing"];
    root.style.removeProperty("--frame-max-height");
  }
}
