import { describe, expect, it } from "vitest";
import { DRAG_MIME, GHOST_CLASS, dragPayload, fillDrag, setDragGhost } from "../src/picker/drag";
import { MAX_LINK_NAME, type PickTarget } from "../src/model";

const table: PickTarget = { kind: "table", catalog: "mlb", namespace: "lahman", name: "batting" };
const view: PickTarget = { kind: "view", catalog: "mlb", namespace: "lahman", name: "top_hitters" };
const ns: PickTarget = { kind: "namespace", catalog: "sales", namespace: "crm" };
const cat: PickTarget = { kind: "catalog", catalog: "sales" };

/** happy-dom's DataTransfer behaves as a browser's for the surface the picker writes. */
const transfer = () => new DataTransfer();

describe("dragPayload", () => {
  it("names a table exactly as the Kobe drop contract expects", () => {
    expect(DRAG_MIME).toBe("application/x-catalyst-lakehouse+json");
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

describe("fillDrag", () => {
  it("offers a copy with the backticked identifier as text and the JSON payload", () => {
    const dt = transfer();
    fillDrag(dt, table);
    expect(dt.effectAllowed).toBe("copy");
    expect([...dt.types]).toEqual(["text/plain", DRAG_MIME]);
    expect(dt.getData("text/plain")).toBe("`mlb.lahman.batting`");
    expect(JSON.parse(dt.getData(DRAG_MIME))).toEqual(dragPayload(table));
  });

  it("still offers the text when the payload is over the caps", () => {
    const dt = transfer();
    const long: PickTarget = { kind: "catalog", catalog: "y".repeat(MAX_LINK_NAME + 1) };
    fillDrag(dt, long);
    expect([...dt.types]).toEqual(["text/plain"]);
    expect(dt.getData("text/plain")).toBe("`" + "y".repeat(MAX_LINK_NAME + 1) + "`");
  });
});

describe("setDragGhost", () => {
  it("writes the text into the ghost and offers it as the drag image", () => {
    const seen: string[] = [];
    const dt = { setDragImage: (el: Element) => void seen.push(el.textContent ?? "") } as unknown as DataTransfer;
    const ghost = document.createElement("span");
    setDragGhost(dt, ghost, "`mlb.lahman.batting`");
    expect(seen).toEqual(["`mlb.lahman.batting`"]);
    expect(ghost.textContent).toBe("`mlb.lahman.batting`");
    expect(GHOST_CLASS).toBe("drag-ghost");
  });

  it("tolerates a missing ghost and a host whose setDragImage is missing or throws", () => {
    const ghost = document.createElement("span");
    expect(() => setDragGhost({} as DataTransfer, ghost, "x")).not.toThrow();
    const throwing = { setDragImage: () => { throw new Error("Not implemented."); } } as unknown as DataTransfer;
    expect(() => setDragGhost(throwing, ghost, "x")).not.toThrow();
    expect(() => setDragGhost(throwing, null, "x")).not.toThrow();
  });
});
