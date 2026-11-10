import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/preact";
import { afterEach, describe, expect, it } from "vitest";
import { Containers } from "../src/foundry/containers/Containers";
import { containersOf } from "../src/foundry/containers/model";
import { fail, fakeBridge, ok } from "./fakeBridge";

afterEach(cleanup);

const ID = "3f2b1c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";
const ID2 = "4f2b1c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";
const launch = {
  workspace_ref: "acme",
  containers: [
    { id: ID, slug: "jupyterlab", name: "JupyterLab", description: "Notebooks", status: "ready", app_port: 8888, supported_types: ["development", "agent"], supports_pause: true },
    { id: ID2, slug: "marimo-ai", name: "Marimo AI", status: "building", supported_types: ["application"], supports_pause: false },
  ],
  count: 2,
};

function rows() {
  return within(screen.getByRole("grid", { name: "Containers" })).getAllByRole("row").slice(1);
}

describe("Containers", () => {
  it("lists one row per Container with status, types, port and pause", () => {
    const { bridge } = fakeBridge({});
    render(<Containers bridge={bridge} listing={containersOf(launch)} />);
    expect(rows().map((r) => r.textContent)).toEqual(["JupyterLabreadydevelopment, agent8888yes", "Marimo AIbuildingapplication—no"]);
    expect(screen.getByText("ready").className).toContain("status-ready");
    expect(screen.getByText("building").className).toContain("status-building");
    expect(screen.getByText("2 containers, 1 ready")).toBeTruthy();
  });

  it("filters by name, slug, description or type", () => {
    const { bridge } = fakeBridge({});
    render(<Containers bridge={bridge} listing={containersOf(launch)} />);
    fireEvent.input(screen.getByPlaceholderText("Filter containers"), { target: { value: "APPLICATION" } });
    expect(rows().map((r) => r.firstElementChild?.textContent)).toEqual(["Marimo AI"]);
    fireEvent.input(screen.getByPlaceholderText("Filter containers"), { target: { value: "notebooks" } });
    expect(rows().map((r) => r.firstElementChild?.textContent)).toEqual(["JupyterLab"]);
  });

  it("selecting a row shows its details and publishes model context; Use in chat sends one message", async () => {
    const { bridge, contexts, messages } = fakeBridge({});
    render(<Containers bridge={bridge} listing={containersOf(launch)} />);
    fireEvent.click(screen.getByText("JupyterLab"));
    const [row] = rows();
    expect(row?.getAttribute("aria-selected")).toBe("true");
    expect(row?.className).toContain("selected");
    expect(screen.getByText(ID).tagName).toBe("CODE");
    expect(screen.getByText("jupyterlab").tagName).toBe("CODE");
    await waitFor(() => expect(contexts.length).toBe(1));
    expect(contexts[0]?.text).toBe(`Selected Container JupyterLab (jupyterlab, id ${ID}): status ready, types development, agent, port 8888.`);
    expect(contexts[0]?.structuredContent).toMatchObject({ container: { id: ID, slug: "jupyterlab", app_port: 8888 } });
    fireEvent.click(screen.getByRole("button", { name: /Use in chat/ }));
    await waitFor(() => expect(messages).toEqual([`Use Container \`jupyterlab\` (id \`${ID}\`)`]));
  });

  it("refresh passes the launch workspace_ref back and shows the truncated note", async () => {
    const { bridge, calls } = fakeBridge({ open_containers: () => ok({ ...launch, containers: launch.containers.slice(0, 1), truncated: true }) });
    render(<Containers bridge={bridge} listing={containersOf(launch)} />);
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(await screen.findByText("1 container, 1 ready (list truncated)")).toBeTruthy();
    expect(calls).toEqual([{ name: "open_containers", args: { workspace_ref: "acme" } }]);
  });

  it("refreshes without arguments when opened without a workspace", async () => {
    const { bridge, calls } = fakeBridge({ open_containers: () => ok({ workspace_ref: "", containers: [] }) });
    render(<Containers bridge={bridge} listing={containersOf({ ...launch, workspace_ref: "" })} />);
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(await screen.findByText("No Containers listed.")).toBeTruthy();
    expect(calls).toEqual([{ name: "open_containers", args: {} }]);
  });

  it("shows a failed refresh as an alert and keeps the list", async () => {
    const { bridge } = fakeBridge({ open_containers: () => fail("Forbidden (HTTP 403)") });
    render(<Containers bridge={bridge} listing={containersOf(launch)} />);
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Forbidden (HTTP 403)");
    expect(rows().length).toBe(2);
  });
});
