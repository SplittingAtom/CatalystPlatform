import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Picker } from "../src/picker/Picker";
import { fakeBridge, ok } from "./fakeBridge";

afterEach(cleanup);

const catalogs = [{ name: "mlb", namespace_count: 1 }];

const responders = {
  list_catalog_namespaces: ({ catalog }: Record<string, unknown>) => ok({ catalog, namespaces: [{ name: "lahman" }] }),
  list_namespace_tables: () => ok({ catalog: "mlb", namespace: "lahman", quality: "gold", objects: [{ name: "batting", kind: "table" }, { name: "top_hitters", kind: "view" }] }),
  open_lakehouse_picker: () => ok({ catalogs: [{ name: "fresh", namespace_count: 0 }], totals: { catalogs: 1, namespaces: 0 } }),
};

describe("Picker", () => {
  it("expands with one tools/call per node and inserts exactly the backticked identifier", async () => {
    const { bridge, calls, messages } = fakeBridge(responders);
    render(<Picker bridge={bridge} catalogs={catalogs} />);
    fireEvent.click(screen.getByLabelText("Expand mlb"));
    fireEvent.click(await screen.findByLabelText("Expand lahman"));
    fireEvent.click(await screen.findByText("batting"));
    await waitFor(() => expect(messages).toEqual(["`mlb.lahman.batting`"]));
    fireEvent.click(screen.getByText("top_hitters"));
    fireEvent.click(screen.getByText("lahman"));
    fireEvent.click(screen.getByText("mlb"));
    await waitFor(() => expect(messages).toEqual(["`mlb.lahman.batting`", "`mlb.lahman.top_hitters`", "`mlb.lahman`", "`mlb`"]));
    expect(calls.map((c) => c.name)).toEqual(["list_catalog_namespaces", "list_namespace_tables"]);
    // Collapsing and re-expanding makes no further call.
    fireEvent.click(screen.getByLabelText("Collapse mlb"));
    fireEvent.click(screen.getByLabelText("Expand mlb"));
    expect(calls.length).toBe(2);
  });

  it("sends the text block unchanged plus one resource_link carrying the item kind (Kobe chips)", async () => {
    const { bridge, sent } = fakeBridge(responders);
    render(<Picker bridge={bridge} catalogs={catalogs} />);
    fireEvent.click(screen.getByLabelText("Expand mlb"));
    fireEvent.click(await screen.findByLabelText("Expand lahman"));
    fireEvent.click(await screen.findByText("batting"));
    await waitFor(() => expect(sent.length).toBe(1));
    expect(sent[0]).toEqual([
      { type: "text", text: "`mlb.lahman.batting`" },
      { type: "resource_link", uri: "catalyst://lakehouse/mlb/lahman/batting", name: "mlb.lahman.batting", title: "batting", _meta: { "io.kobe/item-kind": "table" } },
    ]);
    fireEvent.click(screen.getByText("top_hitters"));
    fireEvent.click(screen.getByText("lahman"));
    fireEvent.click(screen.getByText("mlb"));
    await waitFor(() => expect(sent.length).toBe(4));
    expect(sent.slice(1).map((c) => c[1])).toEqual([
      { type: "resource_link", uri: "catalyst://lakehouse/mlb/lahman/top_hitters", name: "mlb.lahman.top_hitters", title: "top_hitters", _meta: { "io.kobe/item-kind": "view" } },
      { type: "resource_link", uri: "catalyst://lakehouse/mlb/lahman", name: "mlb.lahman", title: "lahman", _meta: { "io.kobe/item-kind": "namespace" } },
      { type: "resource_link", uri: "catalyst://lakehouse/mlb", name: "mlb", title: "mlb", _meta: { "io.kobe/item-kind": "catalog" } },
    ]);
    // One link per click, never more.
    expect(sent.every((c) => c.length === 2)).toBe(true);
  });

  it("never publishes model context (the picker only inserts)", async () => {
    const { bridge, contexts, messages } = fakeBridge(responders);
    render(<Picker bridge={bridge} catalogs={catalogs} />);
    fireEvent.click(screen.getByText("mlb"));
    await waitFor(() => expect(messages.length).toBe(1));
    expect(contexts).toEqual([]);
  });

  it("is just the tree: no header, hint, refresh button or insert confirmation", async () => {
    const { bridge, calls, messages } = fakeBridge(responders);
    const { container } = render(<Picker bridge={bridge} catalogs={catalogs} />);
    expect(container.querySelector("header")).toBeNull();
    expect(screen.queryByText("Catalyst · Picker")).toBeNull();
    expect(screen.queryByText("Click a name to insert it into the chat")).toBeNull();
    expect(screen.queryByRole("button", { name: "Refresh" })).toBeNull();
    expect(screen.queryByRole("status")).toBeNull();
    fireEvent.click(screen.getByText("mlb"));
    await waitFor(() => expect(messages).toEqual(["`mlb`"]));
    expect(screen.queryByRole("status")).toBeNull();
    expect(screen.queryByText(/^Inserted /)).toBeNull();
    expect(calls).toEqual([]);
  });

  it("shows the host's refusal of an insert", async () => {
    const { bridge } = fakeBridge(responders);
    bridge.sendMessage = async () => {
      throw new Error("composer closed");
    };
    render(<Picker bridge={bridge} catalogs={catalogs} />);
    fireEvent.click(screen.getByText("mlb"));
    expect(await screen.findByText("composer closed")).toBeTruthy();
  });
});

/** Stubs pointer capture on a row (happy-dom refuses pointer ids it has not seen). */
function capturable(el: HTMLElement) {
  const held = new Set<number>();
  el.setPointerCapture = (id: number) => void held.add(id);
  el.releasePointerCapture = (id: number) => void held.delete(id);
  el.hasPointerCapture = (id: number) => held.has(id);
  return held;
}

function pointer(el: Element, type: string, x: number, y: number, init: PointerEventInit = {}) {
  el.dispatchEvent(new PointerEvent(type, { bubbles: true, cancelable: true, clientX: x, clientY: y, pointerId: 1, button: 0, isPrimary: true, ...init }));
}

async function openTree(bridge: Parameters<typeof Picker>[0]["bridge"]) {
  render(<Picker bridge={bridge} catalogs={catalogs} />);
  fireEvent.click(screen.getByLabelText("Expand mlb"));
  fireEvent.click(await screen.findByLabelText("Expand lahman"));
  return (await screen.findByText("batting")).closest("button")!;
}

describe("Picker pointer drag", () => {
  beforeEach(() => vi.useFakeTimers({ toFake: ["requestAnimationFrame", "cancelAnimationFrame", "performance"] }));
  afterEach(() => vi.useRealTimers());

  it("no row is natively draggable and there is no in-frame ghost", async () => {
    const { bridge } = fakeBridge(responders);
    const row = await openTree(bridge);
    for (const el of [row, ...["top_hitters", "lahman", "mlb"].map((n) => screen.getByText(n).closest("button")!)]) {
      expect(el.getAttribute("draggable")).toBeNull();
    }
    expect(document.querySelector(".drag-ghost")).toBeNull();
  });

  it("a drag past 6 px posts start, moves and end with the click's item, and inserts nothing itself", async () => {
    const { bridge, drags, messages, sent } = fakeBridge(responders);
    const row = await openTree(bridge);
    const held = capturable(row);
    pointer(row, "pointerdown", 20, 30);
    pointer(row, "pointermove", 23, 33);
    expect(drags).toEqual([]);
    pointer(row, "pointermove", 30, 30);
    expect(held.has(1)).toBe(true);
    expect(row.classList.contains("dragging")).toBe(true);
    pointer(row, "pointermove", 200, -50);
    vi.advanceTimersByTime(16);
    pointer(row, "pointerup", 420, -80);
    fireEvent.click(row);
    expect(drags).toEqual([
      ["start", { item: { kind: "table", catalog: "mlb", namespace: "lahman", name: "batting", identifier: "mlb.lahman.batting", uri: "catalyst://lakehouse/mlb/lahman/batting" }, x: 30, y: 30 }],
      ["move", { x: 200, y: -50 }],
      ["end", { x: 420, y: -80 }],
    ]);
    expect(held.size).toBe(0);
    expect(row.classList.contains("dragging")).toBe(false);
    // The click that follows the drag is suppressed; the next one inserts.
    expect(messages).toEqual([]);
    expect(sent).toEqual([]);
    vi.useRealTimers();
    await new Promise((r) => setTimeout(r, 0));
    fireEvent.click(row);
    await waitFor(() => expect(messages).toEqual(["`mlb.lahman.batting`"]));
  });

  it("each kind drags its own item", async () => {
    const { bridge, drags } = fakeBridge(responders);
    await openTree(bridge);
    for (const name of ["top_hitters", "lahman", "mlb"]) {
      const el = screen.getByText(name).closest("button")!;
      capturable(el);
      pointer(el, "pointerdown", 0, 0);
      pointer(el, "pointermove", 0, 10);
      pointer(el, "pointercancel", 0, 10);
    }
    expect(drags.filter(([m]) => m === "start").map(([, p]) => (p.item as { kind: string }).kind)).toEqual(["view", "namespace", "catalog"]);
    expect(drags.filter(([m]) => m === "cancel").length).toBe(3);
  });

  it("a press and release under the threshold is a click (ui/message as before)", async () => {
    const { bridge, drags, messages } = fakeBridge(responders);
    const row = await openTree(bridge);
    capturable(row);
    pointer(row, "pointerdown", 20, 30);
    pointer(row, "pointermove", 24, 34);
    pointer(row, "pointerup", 24, 34);
    fireEvent.click(row);
    await waitFor(() => expect(messages).toEqual(["`mlb.lahman.batting`"]));
    expect(drags).toEqual([]);
  });

  it("Escape cancels the drag and the release inserts nothing", async () => {
    const { bridge, drags, messages } = fakeBridge(responders);
    const row = await openTree(bridge);
    capturable(row);
    pointer(row, "pointerdown", 0, 0);
    pointer(row, "pointermove", 10, 0);
    fireEvent.keyDown(window, { key: "Escape" });
    pointer(row, "pointerup", 10, 0);
    fireEvent.click(row);
    expect(drags.map(([m]) => m)).toEqual(["start", "cancel"]);
    expect(messages).toEqual([]);
  });

  it("keyboard activation still inserts (touch-action: pan-y lives in drag.css; vitest drops CSS)", async () => {
    const { bridge, messages } = fakeBridge(responders);
    const row = await openTree(bridge);
    // Enter/Space on a button is a click event with no pointer press before it.
    fireEvent.click(row, { detail: 0 });
    await waitFor(() => expect(messages).toEqual(["`mlb.lahman.batting`"]));
  });
});

describe("Picker guards", () => {
  it("never renders, so never sends, names that fail the identifier rule", async () => {
    const hostile = {
      list_catalog_namespaces: () => ok({ namespaces: [{ name: "ok_ns" }, { name: "Bad Name`" }, { name: "x".repeat(300) }] }),
      list_namespace_tables: () => ok({ objects: [{ name: "fine", kind: "table" }, { name: "`; DROP", kind: "table" }, { name: "weird", kind: "blob" }] }),
    };
    const { bridge, messages } = fakeBridge(hostile);
    render(<Picker bridge={bridge} catalogs={[{ name: "mlb", namespace_count: 1 }]} />);
    fireEvent.click(screen.getByLabelText("Expand mlb"));
    expect(await screen.findByText("ok_ns")).toBeTruthy();
    expect(screen.queryByText("Bad Name`")).toBeNull();
    fireEvent.click(screen.getByLabelText("Expand ok_ns"));
    expect(await screen.findByText("fine")).toBeTruthy();
    expect(screen.queryByText("`; DROP")).toBeNull();
    expect(screen.queryByText("weird")).toBeNull();
    fireEvent.click(screen.getByText("fine"));
    await waitFor(() => expect(messages).toEqual(["`mlb.ok_ns.fine`"]));
  });
});
