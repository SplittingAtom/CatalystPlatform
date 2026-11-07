import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it } from "vitest";
import { WorkspacePicker } from "../src/foundry/WorkspacePicker";
import { fakeBridge, ok } from "./fakeBridge";

afterEach(cleanup);

const ID = "3f2b1c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";
const workspaces = [{ ref: "acme", name: "Acme Inc" }];

const responders = {
  list_projects: ({ workspace_ref }: Record<string, unknown>) =>
    ok({ workspace_ref, projects: [{ ref: "site", project_ref: "acme/site", private: true }, { ref: "docs", project_ref: "acme/docs", private: false }], count: 2 }),
  list_runtimes: ({ project_ref }: Record<string, unknown>) =>
    ok({ runtimes: project_ref === "site" ? [{ id: ID, name: "my-app", type: "application", status: "running" }] : [] }),
  open_workspace_picker: () => ok({ workspaces: [{ ref: "fresh", name: "fresh" }], count: 1 }),
};

describe("WorkspacePicker", () => {
  it("makes one tools/call per first expansion with the contract arguments", async () => {
    const { bridge, calls } = fakeBridge(responders);
    render(<WorkspacePicker bridge={bridge} workspaces={workspaces} />);
    expect(screen.getByText("Acme Inc")).toBeTruthy();
    fireEvent.click(screen.getByLabelText("Expand acme"));
    fireEvent.click(await screen.findByLabelText("Expand site"));
    expect(await screen.findByText("my-app")).toBeTruthy();
    expect(screen.getByText("running")).toBeTruthy();
    expect(screen.getByText("private")).toBeTruthy();
    expect(calls).toEqual([
      { name: "list_projects", args: { workspace_ref: "acme" } },
      { name: "list_runtimes", args: { workspace_ref: "acme", project_ref: "site", type: "application" } },
    ]);
    fireEvent.click(screen.getByLabelText("Collapse acme"));
    fireEvent.click(screen.getByLabelText("Expand acme"));
    fireEvent.click(screen.getByLabelText("Expand docs"));
    expect(await screen.findByText("No applications")).toBeTruthy();
    expect(calls.length).toBe(3);
  });

  it("inserts exact texts with resource_links and never model context", async () => {
    const { bridge, sent, contexts } = fakeBridge(responders);
    render(<WorkspacePicker bridge={bridge} workspaces={workspaces} />);
    fireEvent.click(screen.getByLabelText("Expand acme"));
    fireEvent.click(await screen.findByLabelText("Expand site"));
    fireEvent.click(await screen.findByText("my-app"));
    fireEvent.click(screen.getByText("site"));
    fireEvent.click(screen.getByText("Acme Inc"));
    await waitFor(() => expect(sent.length).toBe(3));
    expect(sent[0]).toEqual([
      { type: "text", text: "application `my-app` (runtime_id `" + ID + "`) in `acme/site`" },
      { type: "resource_link", uri: `catalyst://foundry/acme/site/${ID}`, name: `acme/site/${ID}`, title: "my-app", _meta: { "io.kobe/item-kind": "application" } },
    ]);
    expect(sent[1]).toEqual([
      { type: "text", text: "`acme/site`" },
      { type: "resource_link", uri: "catalyst://foundry/acme/site", name: "acme/site", title: "site", _meta: { "io.kobe/item-kind": "project" } },
    ]);
    expect(sent[2]).toEqual([
      { type: "text", text: "`acme`" },
      { type: "resource_link", uri: "catalyst://foundry/acme", name: "acme", title: "acme", _meta: { "io.kobe/item-kind": "workspace" } },
    ]);
    expect(contexts).toEqual([]);
    expect(await screen.findByText("Inserted `acme`")).toBeTruthy();
  });

  it("opens an application that has a URL in a new window and still offers insert", async () => {
    const withURL = {
      ...responders,
      list_runtimes: () => ok({ runtimes: [{ id: ID, name: "my-app", type: "application", status: "ready", url: "https://circle.app.foundry.example" }] }),
    };
    const { bridge, sent, opened } = fakeBridge(withURL);
    render(<WorkspacePicker bridge={bridge} workspaces={workspaces} />);
    fireEvent.click(screen.getByLabelText("Expand acme"));
    fireEvent.click(await screen.findByLabelText("Expand site"));
    fireEvent.click(await screen.findByText("my-app"));
    await waitFor(() => expect(opened).toEqual(["https://circle.app.foundry.example"]));
    expect(sent).toEqual([]);
    expect(await screen.findByText("Opened my-app in a new window")).toBeTruthy();
    fireEvent.click(screen.getByLabelText("Insert my-app"));
    await waitFor(() => expect(sent.length).toBe(1));
    expect(opened).toHaveLength(1);
  });

  it("inserts a link into the chat when the host cannot open links (Kobe)", async () => {
    const withURL = {
      ...responders,
      list_runtimes: () => ok({ runtimes: [{ id: ID, name: "my-app", type: "application", status: "ready", url: "https://circle.app.foundry.example" }] }),
    };
    const { bridge, sent, opened } = fakeBridge(withURL, { openLinks: false });
    render(<WorkspacePicker bridge={bridge} workspaces={workspaces} />);
    fireEvent.click(screen.getByLabelText("Expand acme"));
    fireEvent.click(await screen.findByLabelText("Expand site"));
    fireEvent.click(await screen.findByText("my-app"));
    await waitFor(() => expect(sent.length).toBe(1));
    expect(opened).toEqual([]);
    expect(sent[0]).toEqual([
      { type: "text", text: "Open my-app: https://circle.app.foundry.example" },
      { type: "resource_link", uri: "https://circle.app.foundry.example", name: "my-app", title: "my-app", _meta: { "io.kobe/item-kind": "application" } },
    ]);
    expect((await screen.findByRole("status")).textContent).toContain("https://circle.app.foundry.example");
  });

  it("ignores a URL the server did not shape as an app host", async () => {
    const bad = {
      ...responders,
      list_runtimes: () => ok({ runtimes: [{ id: ID, name: "my-app", type: "application", status: "ready", url: "https://evil.example/x?y=1" }] }),
    };
    const { bridge, sent, opened } = fakeBridge(bad);
    render(<WorkspacePicker bridge={bridge} workspaces={workspaces} />);
    fireEvent.click(screen.getByLabelText("Expand acme"));
    fireEvent.click(await screen.findByLabelText("Expand site"));
    fireEvent.click(await screen.findByText("my-app"));
    await waitFor(() => expect(sent.length).toBe(1));
    expect(opened).toEqual([]);
    expect(screen.queryByLabelText("Insert my-app")).toBeNull();
  });

  it("refreshes from open_workspace_picker", async () => {
    const { bridge, calls } = fakeBridge(responders);
    render(<WorkspacePicker bridge={bridge} workspaces={workspaces} />);
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(await screen.findByText("fresh")).toBeTruthy();
    expect(calls.map((c) => c.name)).toEqual(["open_workspace_picker"]);
  });

  it("shows the host's refusal", async () => {
    const { bridge } = fakeBridge(responders);
    bridge.sendMessage = async () => {
      throw new Error("composer closed");
    };
    render(<WorkspacePicker bridge={bridge} workspaces={workspaces} />);
    fireEvent.click(screen.getByText("Acme Inc"));
    expect(await screen.findByText("composer closed")).toBeTruthy();
  });

  it("drops hostile names and non-application runtimes", async () => {
    const hostile = {
      list_projects: () => ok({ projects: [{ ref: "fine" }, { ref: ".." }, { ref: "a b`" }] }),
      list_runtimes: () => ok({ runtimes: [{ id: ID, name: "ok-app", type: "application", status: "running" }, { id: "x", name: "bad", type: "application", status: "running" }, { id: ID.replace("3f", "4f"), name: "ag", type: "agent", status: "running" }] }),
    };
    const { bridge } = fakeBridge(hostile);
    render(<WorkspacePicker bridge={bridge} workspaces={[{ ref: "acme", name: "acme" }]} />);
    fireEvent.click(screen.getByLabelText("Expand acme"));
    fireEvent.click(await screen.findByLabelText("Expand fine"));
    expect(await screen.findByText("ok-app")).toBeTruthy();
    expect(screen.queryByText("..")).toBeNull();
    expect(screen.queryByText("a b`")).toBeNull();
    expect(screen.queryByText("bad")).toBeNull();
    expect(screen.queryByText("ag")).toBeNull();
  });
});
