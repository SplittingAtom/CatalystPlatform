// Drag-to-composer for the Lakehouse Picker (owner request 2026-11-07; CAT-247).
// Chromium never delivers a native HTML5 drag out of a cross-origin (sandboxed)
// frame to the host page (crbug.com/59081), so the picker drives the drag with
// pointer events instead and tells the host over the bridge (DRAG-CONTRACT,
// Kobe KOBE-553): past a 6 px move the row captures the pointer (capture keeps
// pointermove/pointerup coming while the pointer is outside the frame, in
// frame-relative CSS pixels) and the picker posts drag-start {item, x, y},
// drag-move {x, y} (at most one per animation frame and 30 per second),
// drag-end {x, y} or drag-cancel {}. The host draws the ghost and the drop cue
// and inserts the item; the frame draws nothing outside itself.
import type { PickerBridge } from "./pickerBridge";
import { pickLink, type ItemKind, type PickTarget } from "../model";

/** One dragged lake item: the resource_link's facts, flattened for a drop target. */
export interface DragPayload {
  kind: ItemKind;
  catalog: string;
  namespace?: string;
  name?: string;
  /** The dotted identifier without backticks. */
  identifier: string;
  /** The same `catalyst://lakehouse/...` URI the click's resource_link names. */
  uri: string;
}

/** Null exactly when the click would send no resource_link (over the caps). */
export function dragPayload(t: PickTarget): DragPayload | null {
  const link = pickLink(t);
  if (!link) return null;
  return {
    kind: t.kind,
    catalog: t.catalog,
    ...(t.kind === "catalog" ? {} : { namespace: t.namespace }),
    ...(t.kind === "catalog" || t.kind === "namespace" ? {} : { name: t.name }),
    identifier: link.name,
    uri: link.uri,
  };
}

/** CSS pixels the pointer must travel from its pointerdown before a press becomes a drag. */
export const DRAG_THRESHOLD_PX = 6;
/** At most this many drag-move notifications in any one second. */
export const MAX_MOVES_PER_SECOND = 30;
/**
 * Minimum gap between moves: 2 ms under 1000/30 so 60 Hz frames (16 to 16.7 ms apart,
 * jittery) send on every other frame; the one-second window below keeps the hard cap.
 */
const MIN_MOVE_GAP_MS = 1000 / MAX_MOVES_PER_SECOND - 2;
/** Class the row carries while it is being dragged (in-frame feedback only). */
export const DRAGGING_CLASS = "dragging";

/** The part of the Bridge a drag talks to. */
export type DragBridge = Pick<PickerBridge, "dragStart" | "dragMove" | "dragEnd" | "dragCancel">;

interface Press {
  readonly pointerId: number;
  readonly el: HTMLElement;
  readonly item: DragPayload;
  readonly x0: number;
  readonly y0: number;
  /** "pressed" until the threshold, "dragging" after drag-start, "cancelled" after Escape until the release. */
  readonly phase: "pressed" | "dragging" | "cancelled";
}

/**
 * One picker's pointer drag. Rows call `down` from onPointerDown and
 * `consumeClick` first thing in onClick; for the length of a press the
 * controller listens on the window (moves, release, cancel, Escape), on the
 * row (lostpointercapture) and on the document (visibility).
 */
export class PointerDrag {
  private press: Press | null = null;
  private pending: { x: number; y: number } | null = null;
  private frame: number | null = null;
  /** performance.now() of the moves sent in the last second, oldest first. */
  private sentMoves: number[] = [];
  private suppressNextClick = false;
  private suppressTimer: ReturnType<typeof setTimeout> | null = null;

  constructor(private readonly bridge: DragBridge) {}

  /** pointerdown on a pick row: arms a press (primary button only; no item, no drag). */
  down(e: PointerEvent, el: HTMLElement, item: DragPayload | null): void {
    if (this.press) this.abort();
    this.clearSuppression();
    if (!item || !e.isPrimary || e.button !== 0) return;
    this.press = { pointerId: e.pointerId, el, item, x0: e.clientX, y0: e.clientY, phase: "pressed" };
    window.addEventListener("pointermove", this.onMove);
    window.addEventListener("pointerup", this.onUp);
    window.addEventListener("pointercancel", this.onCancel);
    window.addEventListener("keydown", this.onKey);
    el.addEventListener("lostpointercapture", this.onLost);
    document.addEventListener("visibilitychange", this.onVisibility);
  }

  /** True (and the click is to be ignored) exactly once after a drag or a cancelled drag. */
  consumeClick(): boolean {
    if (!this.suppressNextClick) return false;
    this.clearSuppression();
    return true;
  }

  /** True while a drag-start has been sent and neither end nor cancel has. */
  get dragging(): boolean {
    return this.press?.phase === "dragging";
  }

  /** Tears everything down (unmount); a live drag is cancelled. */
  dispose(): void {
    this.abort();
    this.clearSuppression();
  }

  private ours(e: PointerEvent): Press | null {
    return this.press && e.pointerId === this.press.pointerId ? this.press : null;
  }

  private readonly onMove = (e: PointerEvent) => {
    const p = this.ours(e);
    if (!p) return;
    if (p.phase === "pressed") {
      if (Math.hypot(e.clientX - p.x0, e.clientY - p.y0) <= DRAG_THRESHOLD_PX) return;
      this.press = { ...p, phase: "dragging" };
      try {
        p.el.setPointerCapture(p.pointerId);
      } catch {
        // The pointer is gone already; pointercancel follows.
      }
      p.el.classList.add(DRAGGING_CLASS);
      this.sentMoves = [];
      this.bridge.dragStart(p.item, e.clientX, e.clientY);
    } else if (p.phase === "dragging") {
      this.pending = { x: e.clientX, y: e.clientY };
      this.schedule();
    }
  };

  private readonly onUp = (e: PointerEvent) => {
    const p = this.ours(e);
    if (!p) return;
    if (p.phase === "dragging") this.bridge.dragEnd(e.clientX, e.clientY);
    if (p.phase !== "pressed") this.suppressClick();
    this.finish();
  };

  private readonly onCancel = (e: PointerEvent) => {
    if (!this.ours(e)) return;
    this.abort();
  };

  /** Capture lost without a pointerup (the up path finishes first and unhooks this). */
  private readonly onLost = (e: PointerEvent) => {
    const p = this.ours(e);
    if (p?.phase === "dragging") this.abort();
  };

  private readonly onKey = (e: KeyboardEvent) => {
    if (e.key !== "Escape" || this.press?.phase !== "dragging") return;
    e.preventDefault();
    this.cancelUntilRelease();
  };

  private readonly onVisibility = () => {
    if (document.visibilityState === "hidden" && this.press?.phase === "dragging") this.cancelUntilRelease();
  };

  /** Escape or hidden: cancel now, but keep swallowing this press so its release is no click. */
  private cancelUntilRelease(): void {
    const p = this.press;
    if (!p) return;
    this.press = { ...p, phase: "cancelled" };
    this.stopMoves();
    this.release(p);
    this.bridge.dragCancel();
  }

  /** Ends the press; a live drag is cancelled. */
  private abort(): void {
    if (this.press?.phase === "dragging") this.bridge.dragCancel();
    this.finish();
  }

  private finish(): void {
    const p = this.press;
    if (!p) return;
    this.press = null;
    this.stopMoves();
    window.removeEventListener("pointermove", this.onMove);
    window.removeEventListener("pointerup", this.onUp);
    window.removeEventListener("pointercancel", this.onCancel);
    window.removeEventListener("keydown", this.onKey);
    p.el.removeEventListener("lostpointercapture", this.onLost);
    document.removeEventListener("visibilitychange", this.onVisibility);
    this.release(p);
  }

  private release(p: Press): void {
    p.el.classList.remove(DRAGGING_CLASS);
    try {
      if (p.el.hasPointerCapture?.(p.pointerId)) p.el.releasePointerCapture(p.pointerId);
    } catch {
      // Already released.
    }
  }

  private schedule(): void {
    if (this.frame === null) this.frame = requestAnimationFrame(this.flush);
  }

  /** One frame: send the latest point unless that would exceed the per-second budget (then retry next frame). */
  private readonly flush = () => {
    this.frame = null;
    if (!this.pending || this.press?.phase !== "dragging") return;
    const now = performance.now();
    const recent = this.sentMoves.filter((t) => now - t < 1000);
    const last = recent[recent.length - 1];
    if ((last !== undefined && now - last < MIN_MOVE_GAP_MS) || recent.length >= MAX_MOVES_PER_SECOND) {
      this.sentMoves = recent;
      this.schedule();
      return;
    }
    this.sentMoves = [...recent, now];
    const { x, y } = this.pending;
    this.pending = null;
    this.bridge.dragMove(x, y);
  };

  private stopMoves(): void {
    if (this.frame !== null) cancelAnimationFrame(this.frame);
    this.frame = null;
    this.pending = null;
  }

  /** The click that follows this release (same task in browsers) is ignored; nothing later is. */
  private suppressClick(): void {
    this.clearSuppression();
    this.suppressNextClick = true;
    this.suppressTimer = setTimeout(() => this.clearSuppression(), 0);
  }

  private clearSuppression(): void {
    if (this.suppressTimer !== null) clearTimeout(this.suppressTimer);
    this.suppressTimer = null;
    this.suppressNextClick = false;
  }
}
