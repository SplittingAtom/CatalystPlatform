import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DRAGGING_CLASS, DRAG_THRESHOLD_PX, MAX_MOVES_PER_SECOND, PointerDrag, dragPayload, type DragBridge, type DragPayload } from "../src/picker/drag";
import { MAX_LINK_NAME, type PickTarget } from "../src/model";

const table: PickTarget = { kind: "table", catalog: "mlb", namespace: "lahman", name: "batting" };
const view: PickTarget = { kind: "view", catalog: "mlb", namespace: "lahman", name: "top_hitters" };
const ns: PickTarget = { kind: "namespace", catalog: "sales", namespace: "crm" };
const cat: PickTarget = { kind: "catalog", catalog: "sales" };

describe("dragPayload", () => {
  it("names a table exactly as the Kobe drop contract expects", () => {
    expect(dragPayload(table)).toEqual({
      kind: "table",
      catalog: "mlb",
      namespace: "lahman",
      name: "batting",
      identifier: "mlb.lahman.batting",
      uri: "catalyst://lakehouse/mlb/lahman/batting",
    });
  });

  it("carries only the segments a view, namespace or catalog has", () => {
    expect(dragPayload(view)).toEqual({ kind: "view", catalog: "mlb", namespace: "lahman", name: "top_hitters", identifier: "mlb.lahman.top_hitters", uri: "catalyst://lakehouse/mlb/lahman/top_hitters" });
    expect(dragPayload(ns)).toEqual({ kind: "namespace", catalog: "sales", namespace: "crm", identifier: "sales.crm", uri: "catalyst://lakehouse/sales/crm" });
    expect(dragPayload(cat)).toEqual({ kind: "catalog", catalog: "sales", identifier: "sales", uri: "catalyst://lakehouse/sales" });
    expect("namespace" in (dragPayload(cat) ?? {})).toBe(false);
    expect("name" in (dragPayload(ns) ?? {})).toBe(false);
  });

  it("is null beyond the link caps, exactly where the click sends no resource_link", () => {
    expect(dragPayload({ kind: "catalog", catalog: "y".repeat(MAX_LINK_NAME) })).not.toBeNull();
    expect(dragPayload({ kind: "catalog", catalog: "y".repeat(MAX_LINK_NAME + 1) })).toBeNull();
  });
});


type Note = [string, Record<string, unknown>];

function recorder() {
  const notes: Note[] = [];
  const moveTimes: number[] = [];
  const bridge: DragBridge = {
    dragStart: (item, x, y) => void notes.push(["start", { item, x, y }]),
    dragMove: (x, y) => void (notes.push(["move", { x, y }]), moveTimes.push(performance.now())),
    dragEnd: (x, y) => void notes.push(["end", { x, y }]),
    dragCancel: () => void notes.push(["cancel", {}]),
  };
  return { bridge, notes, moveTimes };
}

/** A row whose pointer capture is recorded (happy-dom's would refuse an unknown pointer id). */
function row() {
  const el = document.createElement("button");
  document.body.append(el);
  const captured = new Set<number>();
  const log: string[] = [];
  el.setPointerCapture = (id: number) => void (captured.add(id), log.push(`capture ${id}`));
  el.releasePointerCapture = (id: number) => void (captured.delete(id), log.push(`release ${id}`));
  el.hasPointerCapture = (id: number) => captured.has(id);
  return { el, log };
}

interface P { x?: number; y?: number; id?: number; button?: number; primary?: boolean }
function pe(type: string, { x = 0, y = 0, id = 1, button = 0, primary = true }: P = {}) {
  return new PointerEvent(type, { bubbles: true, cancelable: true, clientX: x, clientY: y, pointerId: id, button, isPrimary: primary });
}

const item = dragPayload(table) as DragPayload;
const FRAME = 16;

describe("PointerDrag", () => {
  let el: HTMLButtonElement;
  let log: string[];
  let notes: Note[];
  let moveTimes: number[];
  let drag: PointerDrag;

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["requestAnimationFrame", "cancelAnimationFrame", "performance", "setTimeout", "clearTimeout"] });
    ({ el, log } = row());
    const r = recorder();
    notes = r.notes;
    moveTimes = r.moveTimes;
    drag = new PointerDrag(r.bridge);
  });

  afterEach(() => {
    drag.dispose();
    el.remove();
    vi.useRealTimers();
  });

  /** pointerdown on the row at (x, y), routed through the controller as the Picker does. */
  const down = (p: P = {}) => {
    const e = pe("pointerdown", p);
    drag.down(e, el, item);
    el.dispatchEvent(e);
  };
  const fire = (type: string, p: P = {}) => el.dispatchEvent(pe(type, p));

  it("stays a press up to the threshold and captures the pointer on the first move past it", () => {
    expect(DRAG_THRESHOLD_PX).toBe(6);
    down({ x: 10, y: 10 });
    fire("pointermove", { x: 14, y: 14 }); // 5.66 px
    fire("pointermove", { x: 16, y: 10 }); // exactly 6 px
    expect(notes).toEqual([]);
    expect(log).toEqual([]);
    expect(drag.dragging).toBe(false);
    fire("pointermove", { x: 17, y: 10 });
    expect(log).toEqual(["capture 1"]);
    expect(notes).toEqual([["start", { item, x: 17, y: 10 }]]);
    expect(drag.dragging).toBe(true);
    expect(el.classList.contains(DRAGGING_CLASS)).toBe(true);
  });

  it("posts drag-end at the release point (frame-relative, even outside the frame), releases and unmarks", () => {
    down({ x: 10, y: 10 });
    fire("pointermove", { x: 30, y: 10 });
    fire("pointerup", { x: -40, y: 900 });
    expect(notes).toEqual([["start", { item, x: 30, y: 10 }], ["end", { x: -40, y: 900 }]]);
    expect(log).toEqual(["capture 1", "release 1"]);
    expect(el.classList.contains(DRAGGING_CLASS)).toBe(false);
    // Implicit capture loss after the up is not a cancel; later moves are not ours.
    fire("lostpointercapture");
    fire("pointermove", { x: 50, y: 50 });
    vi.advanceTimersByTime(100);
    expect(notes.length).toBe(2);
  });

  it("coalesces moves to the latest point once per animation frame", () => {
    down();
    fire("pointermove", { x: 10, y: 0 });
    fire("pointermove", { x: 11, y: 1 });
    fire("pointermove", { x: 12, y: 2 });
    fire("pointermove", { x: 13, y: 3 });
    expect(notes.length).toBe(1);
    vi.advanceTimersByTime(FRAME);
    expect(notes.slice(1)).toEqual([["move", { x: 13, y: 3 }]]);
    // No new move, no new notification.
    vi.advanceTimersByTime(FRAME * 4);
    expect(notes.length).toBe(2);
  });

  it("sends at most 30 moves a second however fast the pointer and the frames are", () => {
    expect(MAX_MOVES_PER_SECOND).toBe(30);
    down();
    fire("pointermove", { x: 10, y: 0 });
    // A move every 4 ms (and frames every 16 ms) for two seconds.
    for (let t = 0; t < 2000; t += 4) {
      fire("pointermove", { x: 10 + t, y: 0 });
      vi.advanceTimersByTime(4);
    }
    // Close to the budget (one per other frame) ...
    expect(moveTimes.length).toBeGreaterThanOrEqual(55);
    // ... at most one per frame ...
    expect(new Set(moveTimes).size).toBe(moveTimes.length);
    // ... and never more than 30 in any one-second window.
    for (const t of moveTimes) expect(moveTimes.filter((u) => u >= t && u - t < 1000).length).toBeLessThanOrEqual(MAX_MOVES_PER_SECOND);
    // Each move carries the latest point at its frame.
    const last = notes[notes.length - 1]![1];
    expect(last.y).toBe(0);
    expect(last.x as number).toBeGreaterThan(1900);
  });

  it("does not send a pending move after the release", () => {
    down();
    fire("pointermove", { x: 10, y: 0 });
    fire("pointermove", { x: 20, y: 0 });
    fire("pointerup", { x: 21, y: 0 });
    vi.advanceTimersByTime(FRAME * 3);
    expect(notes.map(([m]) => m)).toEqual(["start", "end"]);
  });

  it("pointercancel during a drag posts drag-cancel; before the threshold it posts nothing", () => {
    down();
    fire("pointercancel");
    expect(notes).toEqual([]);
    down();
    fire("pointermove", { x: 10, y: 0 });
    fire("pointercancel");
    expect(notes.map(([m]) => m)).toEqual(["start", "cancel"]);
    expect(el.classList.contains(DRAGGING_CLASS)).toBe(false);
    expect(drag.dragging).toBe(false);
  });

  it("lostpointercapture without a pointerup posts drag-cancel", () => {
    down();
    fire("pointermove", { x: 10, y: 0 });
    fire("lostpointercapture");
    fire("pointerup", { x: 10, y: 0 });
    expect(notes.map(([m]) => m)).toEqual(["start", "cancel"]);
  });

  it("Escape cancels the drag, and the release that follows is neither an end nor a click", () => {
    down();
    fire("pointermove", { x: 10, y: 0 });
    fire("pointermove", { x: 20, y: 0 });
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(notes.map(([m]) => m)).toEqual(["start", "cancel"]);
    expect(log).toEqual(["capture 1", "release 1"]);
    fire("pointermove", { x: 30, y: 0 });
    vi.advanceTimersByTime(FRAME * 3);
    fire("pointerup", { x: 30, y: 0 });
    expect(notes.map(([m]) => m)).toEqual(["start", "cancel"]);
    expect(drag.consumeClick()).toBe(true);
  });

  it("other keys and Escape outside a drag do nothing", () => {
    down();
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    fire("pointermove", { x: 10, y: 0 });
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter" }));
    expect(notes.map(([m]) => m)).toEqual(["start"]);
  });

  it("suppresses exactly the click that follows a drag, and no later one", () => {
    down();
    fire("pointermove", { x: 10, y: 0 });
    fire("pointerup", { x: 10, y: 0 });
    expect(drag.consumeClick()).toBe(true);
    expect(drag.consumeClick()).toBe(false);
    // A drag whose release produced no click (pointer elsewhere) leaves no stale suppression.
    down();
    fire("pointermove", { x: 10, y: 0 });
    fire("pointerup", { x: 400, y: 0 });
    vi.advanceTimersByTime(0);
    expect(drag.consumeClick()).toBe(false);
  });

  it("a press and release under the threshold is a plain click", () => {
    down({ x: 5, y: 5 });
    fire("pointermove", { x: 7, y: 7 });
    fire("pointerup", { x: 7, y: 7 });
    expect(notes).toEqual([]);
    expect(drag.consumeClick()).toBe(false);
  });

  it("ignores secondary buttons, non-primary pointers, other pointer ids and items over the caps", () => {
    const e1 = pe("pointerdown", { button: 2 });
    drag.down(e1, el, item);
    fire("pointermove", { x: 50, y: 0 });
    const e2 = pe("pointerdown", { primary: false, id: 2 });
    drag.down(e2, el, item);
    fire("pointermove", { x: 50, y: 0, id: 2 });
    drag.down(pe("pointerdown"), el, null);
    fire("pointermove", { x: 50, y: 0 });
    expect(notes).toEqual([]);
    down({ id: 7 });
    fire("pointermove", { x: 50, y: 0, id: 8 });
    expect(notes).toEqual([]);
    fire("pointermove", { x: 50, y: 0, id: 7 });
    expect(notes.map(([m]) => m)).toEqual(["start"]);
  });

  it("the frame turning hidden cancels a live drag; dispose cancels too", () => {
    down();
    fire("pointermove", { x: 10, y: 0 });
    const vis = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    document.dispatchEvent(new Event("visibilitychange"));
    vis.mockRestore();
    expect(notes.map(([m]) => m)).toEqual(["start", "cancel"]);
    fire("pointerup");
    down();
    fire("pointermove", { x: 10, y: 0 });
    drag.dispose();
    expect(notes.map(([m]) => m)).toEqual(["start", "cancel", "start", "cancel"]);
  });

  it("a capture refused by the browser still starts the drag (the browser cancels it if the pointer is gone)", () => {
    el.setPointerCapture = () => {
      throw new DOMException("gone", "NotFoundError");
    };
    down();
    expect(() => fire("pointermove", { x: 10, y: 0 })).not.toThrow();
    expect(notes.map(([m]) => m)).toEqual(["start"]);
  });
});
