// The Lakehouse Picker's bridge: the shared Bridge plus the pointer-drag
// notifications of the Kobe host extension (DRAG-CONTRACT, CAT-247 / KOBE-553).
// Kept out of bridge.ts so the other three apps' artifacts stay byte-identical.
import type { App } from "@modelcontextprotocol/ext-apps";
import { appBridge, type Bridge } from "../bridge";
import type { DragPayload } from "./drag";

export interface PickerBridge extends Bridge {
  /**
   * Fire-and-forget JSON-RPC notifications to the host; never awaited, never retried.
   * x/y are the pointer's clientX/clientY in the frame's viewport (CSS px, may be
   * negative or beyond the frame).
   */
  dragStart(item: DragPayload, x: number, y: number): void;
  dragMove(x: number, y: number): void;
  dragEnd(x: number, y: number): void;
  dragCancel(): void;
}

/** The host-extension notification methods of a pointer drag (never `ui/*`). */
export const DRAG_METHODS = {
  start: "kobe/notifications/drag-start",
  move: "kobe/notifications/drag-move",
  end: "kobe/notifications/drag-end",
  cancel: "kobe/notifications/drag-cancel",
} as const;

/**
 * Posts one notification through the App's transport: the same
 * window.parent.postMessage channel as every other bridge message. ext-apps
 * 2.0.3 passes methods outside the MCP spec through unvalidated and unwrapped
 * (its notification capability check is a no-op), so no hand-rolled
 * postMessage is needed. A failure (not connected) is dropped, as the contract says.
 */
function notify(app: App, method: string, params: Record<string, unknown>): void {
  try {
    app.notification({ method, params }).catch(() => undefined);
  } catch {
    // Dropped: drag notifications are best effort.
  }
}

export function pickerBridge(app: App): PickerBridge {
  return {
    ...appBridge(app),
    dragStart: (item, x, y) => notify(app, DRAG_METHODS.start, { item, x, y }),
    dragMove: (x, y) => notify(app, DRAG_METHODS.move, { x, y }),
    dragEnd: (x, y) => notify(app, DRAG_METHODS.end, { x, y }),
    dragCancel: () => notify(app, DRAG_METHODS.cancel, {}),
  };
}
