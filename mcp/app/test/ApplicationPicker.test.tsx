import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it } from "vitest";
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
    { runtime_id: A, name: "sales dash", status: "ready", url: URL_A, project_ref: "acme/site" },
    { runtime_id: B, name: "batch ui", status: "stopped", url: "https://acme-batch.app.foundry.example.io" },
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
    const row = screen.getByText("sales dash").closest(".app-row") as HTMLElement;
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
    const row = screen.getByText("batch ui").closest(".app-row") as HTMLElement;
    expect(row.tagName).toBe("DIV");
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
