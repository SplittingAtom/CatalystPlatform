import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { act } from "preact/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApplicationPicker } from "../src/foundry/apps/ApplicationPicker";
import { openedOf, type Opened } from "../src/foundry/apps/model";
import { fail, fakeBridge, ok } from "./fakeBridge";

afterEach(cleanup);

const A = "3f2b1c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";
const B = "4f2b1c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";
const URL_A = "https://acme-dash.app.foundry.example.io";
const PNG = "data:image/png;base64,iVBORw0KGgo=";
const launch = {
  apps: [
    { runtime_id: A, name: "sales dash", status: "ready", url: URL_A, project_ref: "acme/site", workspace_ref: "acme" },
    { runtime_id: B, name: "batch ui", status: "stopped", url: "https://acme-batch.app.foundry.example.io", workspace_ref: "acme" },
  ],
  count: 2,
};
const opened = (v: unknown = launch) => openedOf(v) as Opened;
const icons = ok({ icons: [{ runtime_id: A, icon: PNG }], count: 1 });

describe("ApplicationPicker", () => {
  it("shows each application as logo + name, then swaps in fetched icons", async () => {
    const { bridge, calls } = fakeBridge({ get_app_icons: () => icons });
    const { container } = render(<ApplicationPicker bridge={bridge} opened={opened()} />);
    expect(screen.getByText("sales dash")).toBeTruthy();
    expect(screen.getByText("batch ui")).toBeTruthy();
    // monograms until the icons arrive
    expect(container.querySelectorAll(".app-logo.mono").length).toBe(2);
    await waitFor(() => expect(container.querySelector(".app-logo img")?.getAttribute("src")).toBe(PNG));
    expect(container.querySelectorAll(".app-logo.mono").length).toBe(1); // B has no icon
    expect(calls).toEqual([{ name: "get_app_icons", args: {} }]);
    // logo precedes name in each row
    const row = screen.getByText("sales dash").closest(".app-open") as HTMLElement;
    expect(row.firstElementChild?.className).toContain("app-logo");
  });

  it("opens a ready application through ui/open-link", async () => {
    const { bridge, opened: links } = fakeBridge({ get_app_icons: () => icons });
    render(<ApplicationPicker bridge={bridge} opened={opened()} />);
    const link = screen.getByText("sales dash").closest("a") as HTMLAnchorElement;
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toContain("noopener");
    fireEvent.click(link);
    await waitFor(() => expect(links).toEqual([URL_A]));
    expect(await screen.findByText("Opened sales dash in a new tab")).toBeTruthy();
  });

  it("leaves the click to the anchor when the host cannot open links", async () => {
    const { bridge, opened: links } = fakeBridge({ get_app_icons: () => icons }, { openLinks: false });
    render(<ApplicationPicker bridge={bridge} opened={opened()} />);
    const link = screen.getByText("sales dash").closest("a") as HTMLAnchorElement;
    const notPrevented = fireEvent.click(link);
    expect(notPrevented).toBe(true);
    expect(links).toEqual([]);
    expect(link.getAttribute("href")).toBe(URL_A);
  });

  it("does not make a non-ready application clickable", () => {
    const { bridge } = fakeBridge({ get_app_icons: () => icons });
    render(<ApplicationPicker bridge={bridge} opened={opened()} />);
    const row = screen.getByText("batch ui").closest(".app-open") as HTMLElement;
    expect(row.tagName).toBe("DIV");
    expect(row.className).toContain("inert");
    expect(row.getAttribute("aria-disabled")).toBe("true");
    expect(row.textContent).toContain("Hibernated");
  });

  it("keeps monograms when icons fail and skips the icon call when nothing is ready", async () => {
    const failing = fakeBridge({ get_app_icons: () => fail("nope") });
    const { container } = render(<ApplicationPicker bridge={failing.bridge} opened={opened()} />);
    await waitFor(() => expect(failing.calls.length).toBe(1));
    expect(container.querySelectorAll(".app-logo.mono").length).toBe(2);
    expect(container.querySelector("[role=alert]")).toBeNull();
    cleanup();
    const idle = fakeBridge({});
    render(<ApplicationPicker bridge={idle.bridge} opened={opened({ apps: [launch.apps[1]] })} />);
    expect(idle.calls).toEqual([]);
  });

  it("refreshes the list and reports a refresh failure", async () => {
    const { bridge, calls } = fakeBridge({
      get_app_icons: () => icons,
      open_application_picker: () => ok({ apps: [launch.apps[0]], count: 1 }),
    });
    render(<ApplicationPicker bridge={bridge} opened={opened()} />);
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(screen.queryByText("batch ui")).toBeNull());
    expect(calls.some((c) => c.name === "open_application_picker")).toBe(true);

    cleanup();
    const broken = fakeBridge({ get_app_icons: () => icons, open_application_picker: () => fail("compute down") });
    render(<ApplicationPicker bridge={broken.bridge} opened={opened()} />);
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(await screen.findByText("compute down")).toBeTruthy();
    expect(screen.getByText("sales dash")).toBeTruthy(); // the old list stays
  });

  it("shows empty, loading and partial-failure states", () => {
    const { bridge } = fakeBridge({});
    const { rerender } = render(<ApplicationPicker bridge={bridge} opened={null} />);
    expect(screen.getByText("Loading applications…")).toBeTruthy();
    rerender(<ApplicationPicker bridge={bridge} opened={opened({ apps: [], errors: [{ workspace_ref: "b", error: "x" }] })} />);
    expect(screen.getByText("No applications are deployed in your workspaces.")).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toContain("1 workspace(s) could not be listed");
  });
});

describe("ApplicationPicker icon ordering", () => {
  it("ignores an older icon answer that arrives after a newer one", async () => {
    const OLD = "data:image/png;base64,T0xE";
    const NEW = "data:image/png;base64,TkVX";
    let releaseFirst: (v: unknown) => void = () => {};
    let n = 0;
    const { bridge } = fakeBridge({
      get_app_icons: () => {
        n += 1;
        if (n === 1) return new Promise((r) => { releaseFirst = r; }).then(() => ok({ icons: [{ runtime_id: A, icon: OLD }] }));
        return ok({ icons: [{ runtime_id: A, icon: NEW }] });
      },
      open_application_picker: () => ok(launch),
    });
    const { container } = render(<ApplicationPicker bridge={bridge} opened={opened()} />);
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(container.querySelector(".app-logo img")?.getAttribute("src")).toBe(NEW));
    releaseFirst(undefined);
    await new Promise((r) => setTimeout(r, 20));
    expect(container.querySelector(".app-logo img")?.getAttribute("src")).toBe(NEW);
  });
});

const runtime = (id: string, status: string) => ok({ workspace_ref: "acme", action: "x", runtime: { id, name: "n", status } });

describe("ApplicationPicker start/stop", () => {
  afterEach(() => vi.useRealTimers());

  it("offers play on a stopped app and stop on a running one, outside the open link", () => {
    const { bridge } = fakeBridge({ get_app_icons: () => icons });
    render(<ApplicationPicker bridge={bridge} opened={opened()} />);
    const start = screen.getByRole("button", { name: "Start batch ui" });
    const stop = screen.getByRole("button", { name: "Stop sales dash" });
    expect(start.closest("a")).toBeNull();
    expect(stop.closest("a")).toBeNull();
    expect(screen.queryByRole("button", { name: "Stop batch ui" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Start sales dash" })).toBeNull();
  });

  it("starts an app, then re-reads the list until it is running and opens it", async () => {
    vi.useFakeTimers();
    let listed = 0;
    const { bridge, calls, opened: links } = fakeBridge({
      get_app_icons: () => icons,
      start_runtime: () => runtime(B, "provisioning"),
      open_application_picker: () => {
        listed += 1;
        const b = listed < 2 ? { ...launch.apps[1], status: "starting" } : { ...launch.apps[1], status: "ready" };
        return ok({ apps: [launch.apps[0], b], count: 2 });
      },
    });
    render(<ApplicationPicker bridge={bridge} opened={opened()} />);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Start batch ui" }));
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(calls.find((c) => c.name === "start_runtime")?.args).toEqual({ workspace_ref: "acme", runtime_id: B });
    expect(screen.getByText("Starting batch ui")).toBeTruthy();
    expect(screen.getByText("batch ui").closest(".app-open")?.className).toContain("inert");
    await act(async () => { await vi.advanceTimersByTimeAsync(3001); });
    await act(async () => { await vi.advanceTimersByTimeAsync(3001); });
    expect(listed).toBe(2);
    const link = screen.getByText("batch ui").closest("a") as HTMLAnchorElement;
    expect(link).toBeTruthy();
    expect(screen.getByRole("button", { name: "Stop batch ui" })).toBeTruthy();
    await act(async () => {
      fireEvent.click(link);
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(links).toEqual(["https://acme-batch.app.foundry.example.io"]);
  });

  it("asks before stopping; cancel keeps it running, confirm sends confirm_self", async () => {
    const { bridge, calls, opened: links } = fakeBridge({
      get_app_icons: () => icons,
      stop_runtime: () => runtime(A, "stopping"),
      open_application_picker: () => ok(launch),
    });
    render(<ApplicationPicker bridge={bridge} opened={opened()} />);
    fireEvent.click(screen.getByRole("button", { name: "Stop sales dash" }));
    expect(screen.getByRole("group", { name: "Stop sales dash?" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("group", { name: "Stop sales dash?" })).toBeNull();
    expect(calls.some((c) => c.name === "stop_runtime")).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "Stop sales dash" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm stop sales dash" }));
    expect(await screen.findByText("Stopping sales dash")).toBeTruthy();
    expect(calls.find((c) => c.name === "stop_runtime")?.args).toEqual({ workspace_ref: "acme", runtime_id: A, confirm_self: true });
    // stopping: greyed, not a link, and the logo it had is kept (greyed by CSS)
    const row = screen.getByText("sales dash").closest(".app-open") as HTMLElement;
    expect(row.tagName).toBe("DIV");
    expect(row.querySelector(".app-logo img")?.getAttribute("src")).toBe(PNG);
    expect(links).toEqual([]);
  });

  it("reports a refused action and leaves the row as it was", async () => {
    const { bridge } = fakeBridge({ get_app_icons: () => icons, start_runtime: () => fail("Runtime is locked") });
    render(<ApplicationPicker bridge={bridge} opened={opened()} />);
    fireEvent.click(screen.getByRole("button", { name: "Start batch ui" }));
    expect(await screen.findByText("Could not start batch ui: Runtime is locked")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Start batch ui" })).toBeTruthy();
  });

  it("offers no control when the row has no workspace", () => {
    const { bridge } = fakeBridge({ get_app_icons: () => icons });
    const noWs = { runtime_id: B, name: "batch ui", status: "stopped" };
    render(<ApplicationPicker bridge={bridge} opened={opened({ apps: [noWs] })} />);
    expect(screen.queryByRole("button", { name: "Start batch ui" })).toBeNull();
  });
});
