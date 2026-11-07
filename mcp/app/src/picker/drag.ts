// Drag-to-composer for the Lakehouse Picker (owner request 2026-11-07). A row's
// dragstart fills the DataTransfer so a host page that accepts the drag lands
// in the same state as a click's ui/message: `text/plain` is the backticked
// identifier (any textarea takes it natively), and DRAG_MIME carries the item
// the way the click's resource_link does, so Kobe can render the same chip.
// The sandboxed iframe only starts the drag; the browser carries it across
// documents and the host decides whether to accept it.
import { pickLink, pickText, type ItemKind, type PickTarget } from "../model";

/** The typed payload a Catalyst-aware host reads on drop. */
export const DRAG_MIME = "application/x-catalyst-lakehouse+json";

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

/** The minimal DataTransfer surface the picker writes (keeps tests free of a real one). */
export interface DragTransfer {
  effectAllowed: string;
  setData(type: string, value: string): void;
}

/** Fills a copy-only drag: the text for any host, the JSON for hosts that know Catalyst. */
export function fillDrag(dt: DragTransfer, t: PickTarget): void {
  dt.effectAllowed = "copy";
  dt.setData("text/plain", pickText(t));
  const payload = dragPayload(t);
  if (payload) dt.setData(DRAG_MIME, JSON.stringify(payload));
}

/** Class of the off-screen ghost element the picker renders for drag images. */
export const GHOST_CLASS = "drag-ghost";

/**
 * Points the drag image at the picker's own ghost span (rendered once, kept
 * off-screen; the artifact gate forbids creating elements at run time) after
 * writing the item's text into it. Cosmetic only: a host whose DataTransfer
 * lacks or refuses setDragImage keeps the payload and the browser's default image.
 */
export function setDragGhost(dt: DataTransfer, ghost: HTMLElement | null, text: string): void {
  if (!ghost || typeof dt.setDragImage !== "function") return;
  ghost.textContent = text;
  try {
    dt.setDragImage(ghost, 8, 12);
  } catch {
    // Not supported here; the default drag image is fine.
  }
}
