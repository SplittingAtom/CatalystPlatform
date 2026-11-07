import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it } from "vitest";
import { DRAG_MIME } from "../src/picker/drag";
import { Picker } from "../src/picker/Picker";
import { fakeBridge, ok } from "./fakeBridge";

/** happy-dom's DataTransfer: setData/getData/types/effectAllowed/setDragImage, as a browser's. */
const transfer = () => new DataTransfer();

/**
 * Dispatches dragstart with exactly this transfer. fireEvent.dragStart would build its own
 * DataTransfer and copy the given one's fields onto it read-only, hiding effectAllowed writes.
 */
function dragStart(el: Element, dt?: DataTransfer) {
  const ev = new Event("dragstart", { bubbles: true, cancelable: true });
  if (dt) Object.defineProperty(ev, "dataTransfer", { value: dt });
  el.dispatchEvent(ev);
}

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

describe("Picker drag", () => {
  it("every name is draggable and dragstart fills the transfer with the item's text and JSON", async () => {
    const { bridge, messages } = fakeBridge(responders);
    render(<Picker bridge={bridge} catalogs={catalogs} />);
    fireEvent.click(screen.getByLabelText("Expand mlb"));
    fireEvent.click(await screen.findByLabelText("Expand lahman"));
    const batting = await screen.findByText("batting");
    const row = batting.closest("button");
    expect(row?.getAttribute("draggable")).toBe("true");
    const dt = transfer();
    dragStart(row!, dt);
    expect(dt.effectAllowed).toBe("copy");
    expect(dt.getData("text/plain")).toBe("`mlb.lahman.batting`");
    expect(JSON.parse(dt.getData(DRAG_MIME))).toEqual({ kind: "table", catalog: "mlb", namespace: "lahman", name: "batting", identifier: "mlb.lahman.batting", uri: "catalyst://lakehouse/mlb/lahman/batting" });
    // A drag sends nothing through the bridge; only a click does.
    expect(messages).toEqual([]);
    for (const [name, kind] of [["top_hitters", "view"], ["lahman", "namespace"], ["mlb", "catalog"]] as const) {
      const t = transfer();
      const el = screen.getByText(name).closest("button")!;
      expect(el.getAttribute("draggable")).toBe("true");
      dragStart(el, t);
      expect(JSON.parse(t.getData(DRAG_MIME)).kind).toBe(kind);
    }
    expect(messages).toEqual([]);
    // Chevrons are not drag handles.
    expect(screen.getByLabelText("Collapse mlb").getAttribute("draggable")).toBeNull();
    // The ghost is part of the tree, off-screen, and names the last dragged item.
    expect(document.querySelector(".drag-ghost")?.textContent).toBe("`mlb`");
  });

  it("dragstart without a DataTransfer is harmless", async () => {
    const { bridge } = fakeBridge(responders);
    render(<Picker bridge={bridge} catalogs={catalogs} />);
    expect(() => dragStart(screen.getByText("mlb").closest("button")!)).not.toThrow();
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
