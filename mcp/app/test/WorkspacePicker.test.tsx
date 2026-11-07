import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it } from "vitest";
import { WorkspacePicker } from "../src/foundry/WorkspacePicker";
import { fakeBridge, ok } from "./fakeBridge";

afterEach(cleanup);

const ID = "3f2b1c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";
const URL = "https://circle.app.foundry.example";
const workspaces = [{ ref: "acme", name: "Acme Inc" }];

const responders = {
  list_projects: ({ workspace_ref }: Record<string, unknown>) =>
    ok({ workspace_ref, projects: [{ ref: "site", project_ref: "acme/site", private: true }, { ref: "docs", project_ref: "acme/docs", private: false }], count: 2 }),
  list_runtimes: ({ project_ref }: Record<string, unknown>) =>
    ok({ runtimes: project_ref === "site" ? [{ id: ID, name: "my-app", type: "application", status: "ready", url: URL }] : [] }),
  open_workspace_picker: () => ok({ workspaces: [{ ref: "fresh", name: "fresh" }], count: 1 }),
};

async function expandToApps(bridge: ReturnType<typeof fakeBridge>["bridge"]) {
  render(<WorkspacePicker bridge={bridge} workspaces={workspaces} />);
  fireEvent.click(screen.getByLabelText("Expand acme"));
  fireEvent.click(await screen.findByLabelText("Expand site"));
  return screen.findByText("my-app");
}

describe("WorkspacePicker", () => {
  it("makes one tools/call per first expansion with the contract arguments", async () => {
    const { bridge, calls } = fakeBridge(responders);
    await expandToApps(bridge);
    expect(screen.getByText("ready")).toBeTruthy();
    expect(screen.getByText("private")).toBeTruthy();
    expect(calls).toEqual([
      { name: "list_projects", args: { workspace_ref: "acme" } },
      { name: "list_runtimes", args: { workspace_ref: "acme", project_ref: "site", type: "application" } },
    ]);
    fireEvent.click(screen.getByLabelText("Collapse acme"));
    fireEvent.click(screen.getByLabelText("Expand acme"));
    expect(await screen.findByText("site")).toBeTruthy();
    expect(calls).toHaveLength(2);
  });

  it("clicking a workspace or project name only expands it and sends nothing", async () => {
    const { bridge, sent, opened, contexts } = fakeBridge(responders);
    render(<WorkspacePicker bridge={bridge} workspaces={workspaces} />);
    fireEvent.click(screen.getByText("Acme Inc"));
    fireEvent.click(await screen.findByText("site"));
    expect(await screen.findByText("my-app")).toBeTruthy();
    fireEvent.click(screen.getByText("site"));
    await waitFor(() => expect(screen.queryByText("my-app")).toBeNull());
    expect(sent).toEqual([]);
    expect(opened).toEqual([]);
    expect(contexts).toEqual([]);
  });

  it("opens an application through the host when it offers ui/open-link", async () => {
    const { bridge, sent, opened } = fakeBridge(responders);
    const app = await expandToApps(bridge);
    const link = app.closest("a") as HTMLAnchorElement;
    expect(link.getAttribute("href")).toBe(URL);
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
    const event = new MouseEvent("click", { bubbles: true, cancelable: true });
    link.dispatchEvent(event);
    expect(event.defaultPrevented).toBe(true);
    await waitFor(() => expect(opened).toEqual([URL]));
    expect(sent).toEqual([]);
    expect(await screen.findByText("Opened my-app in a new window")).toBeTruthy();
  });

  it("lets the browser follow the link when the host cannot open links (Kobe)", async () => {
    const { bridge, sent, opened } = fakeBridge(responders, { openLinks: false });
    const app = await expandToApps(bridge);
    const link = app.closest("a") as HTMLAnchorElement;
    const event = new MouseEvent("click", { bubbles: true, cancelable: true });
    link.dispatchEvent(event);
    expect(event.defaultPrevented).toBe(false);
    expect(link.getAttribute("target")).toBe("_blank");
    expect(opened).toEqual([]);
    expect(sent).toEqual([]);
    expect((await screen.findByRole("status")).textContent).toContain(URL);
  });

  it("reports the host's refusal to open and still shows the URL", async () => {
    const { bridge } = fakeBridge(responders);
    bridge.openLink = async () => {
      throw new Error("host closed");
    };
    const app = await expandToApps(bridge);
    fireEvent.click(app);
    const status = await screen.findByRole("status");
    expect(status.textContent).toContain("host closed");
    expect(status.textContent).toContain(URL);
  });

  it("shows an application without a URL, or with a malformed one, as not openable", async () => {
    for (const row of [{ id: ID, name: "my-app", type: "application", status: "provisioning" },
                       { id: ID, name: "my-app", type: "application", status: "ready", url: "https://evil.example/x?y=1" }]) {
      cleanup();
      const { bridge, opened } = fakeBridge({ ...responders, list_runtimes: () => ok({ runtimes: [row] }) });
      const app = await expandToApps(bridge);
      expect(app.closest("a")).toBeNull();
      fireEvent.click(app);
      expect(opened).toEqual([]);
    }
  });

  it("refreshes from open_workspace_picker", async () => {
    const { bridge, calls } = fakeBridge(responders);
    render(<WorkspacePicker bridge={bridge} workspaces={workspaces} />);
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(await screen.findByText("fresh")).toBeTruthy();
    expect(calls.map((c) => c.name)).toEqual(["open_workspace_picker"]);
  });

  it("drops hostile names and non-application runtimes", async () => {
    const hostile = {
      ...responders,
      list_projects: () => ok({ projects: [{ ref: "../x" }, { ref: "ok" }] }),
      list_runtimes: () => ok({ runtimes: [{ id: ID, name: "agent", type: "agent", status: "ready", url: URL }, { id: "nope", name: "bad", type: "application", status: "ready" }] }),
    };
    const { bridge } = fakeBridge(hostile);
    render(<WorkspacePicker bridge={bridge} workspaces={workspaces} />);
    fireEvent.click(screen.getByLabelText("Expand acme"));
    expect(await screen.findByText("ok")).toBeTruthy();
    expect(screen.queryByText("../x")).toBeNull();
    fireEvent.click(screen.getByLabelText("Expand ok"));
    expect(await screen.findByText("No applications")).toBeTruthy();
  });
});
