import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { METRICS_POLL_MS, openedOf, type Opened } from "../src/foundry/runtimes/model";
import { Runtimes } from "../src/foundry/runtimes/Runtimes";
import { fail, fakeBridge, ok } from "./fakeBridge";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

const A = "3f2b1c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";
const B = "4f2b1c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";
const rowA = { id: A, name: "Notebook", type: "development", status: "ready", workspace_ref: "acme", project_ref: "acme/ml", container: "JupyterLab", cpus: 1, memory_mb: 2048, mine: true };
const rowB = { id: B, name: "Dash", type: "application", status: "stopped", workspace_ref: "acme", cpus: 2, memory_mb: 4096 };
const launch = { workspaces: [{ ref: "acme", name: "Acme" }, { ref: "beta" }], workspace_ref: "acme", runtimes: [rowA, rowB], count: 2 };
const metrics = ok({
  workspace_ref: "acme", sampled: 2,
  readings: [{ runtime_id: A, status: "ready", cpu_millicores: 123, memory_mib: 1600, cpus: 1, memory_mb: 2048 }, { runtime_id: B, status: "stopped" }],
});

function opened(v: unknown = launch): Opened {
  return openedOf(v) as Opened;
}

function rows() {
  return within(screen.getByRole("table", { name: "Runtimes" })).getAllByRole("row").slice(1);
}

function metricCalls(calls: { name: string }[]) {
  return calls.filter((c) => c.name === "get_runtimes_metrics");
}

describe("Runtimes", () => {
  it("renders one row per Runtime with bars from the first poll and publishes model context", async () => {
    const { bridge, calls, contexts } = fakeBridge({ get_runtimes_metrics: () => metrics });
    render(<Runtimes bridge={bridge} opened={opened()} />);
    expect(rows().length).toBe(2);
    expect(await screen.findByText("123 m / 1000 m")).toBeTruthy();
    expect(screen.getByText("1600 / 2048 MB")).toBeTruthy();
    expect(calls).toEqual([{ name: "get_runtimes_metrics", args: { workspace_ref: "acme", runtime_ids: [A, B] } }]);
    const [a, b] = rows();
    expect(a?.textContent).toContain("yours");
    expect(a?.textContent).toContain("acme/ml · JupyterLab");
    expect(within(a as HTMLElement).getByText("ready").className).toContain("status-ready");
    expect(within(b as HTMLElement).getByText("stopped").className).toContain("status-stopped");
    const fill = within(a as HTMLElement).getByRole("meter", { name: "Memory of Notebook" }).querySelector(".fill") as HTMLElement;
    expect(fill.style.width).toBe("78.125%");
    expect(fill.className).toContain("warn");
    expect(within(b as HTMLElement).getByRole("meter", { name: "CPU of Dash" }).querySelector(".fill")).toBeNull();
    expect((screen.getByRole("button", { name: "Start Dash" }) as HTMLButtonElement).disabled).toBe(false);
    expect((screen.getByRole("button", { name: "Start Notebook" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Stop Notebook" }) as HTMLButtonElement).disabled).toBe(false);
    expect((screen.getByRole("button", { name: "Stop Dash" }) as HTMLButtonElement).disabled).toBe(true);
    await waitFor(() => expect(contexts.length).toBe(2));
    expect(contexts[0]?.text).toBe("Foundry workspace acme: 2 Runtimes (1 ready, 1 stopped).");
    expect(contexts[0]?.structuredContent).toMatchObject({ workspace_ref: "acme", count: 2, by_status: { ready: 1, stopped: 1 } });
    expect(contexts[1]?.text).toBe("Foundry workspace acme: 2 Runtimes (1 ready, 1 stopped); live: 0.1 of 1 cores, 1.6 of 2 GB in use across 1 running.");
  });

  it("shows a reading's error as a dash with a tooltip and lets its status win", async () => {
    const { bridge } = fakeBridge({ get_runtimes_metrics: () => ok({ readings: [{ runtime_id: A, status: "stopping", error: "metrics-server unavailable" }] }) });
    render(<Runtimes bridge={bridge} opened={opened()} />);
    expect(await screen.findByText("stopping")).toBeTruthy();
    const cell = within(rows()[0] as HTMLElement).getByRole("meter", { name: "CPU of Notebook" }).parentElement as HTMLElement;
    expect(cell.getAttribute("title")).toBe("metrics-server unavailable");
    expect(cell.textContent).toBe("—");
  });

  it("Auto polls once per interval with the row ids, never while hidden", async () => {
    vi.useFakeTimers();
    const { bridge, calls } = fakeBridge({ get_runtimes_metrics: () => metrics });
    render(<Runtimes bridge={bridge} opened={opened()} />);
    await act(async () => void (await vi.advanceTimersByTimeAsync(0)));
    expect(metricCalls(calls).length).toBe(1); // the immediate poll after the list loads
    expect(screen.getByRole("button", { name: "Auto" }).getAttribute("aria-pressed")).toBe("true");
    await act(async () => void (await vi.advanceTimersByTimeAsync(METRICS_POLL_MS)));
    expect(metricCalls(calls).length).toBe(2);
    expect(calls[1]?.args).toEqual({ workspace_ref: "acme", runtime_ids: [A, B] });
    await act(async () => void (await vi.advanceTimersByTimeAsync(METRICS_POLL_MS)));
    expect(metricCalls(calls).length).toBe(3);
    const hidden = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    await act(async () => void (await vi.advanceTimersByTimeAsync(METRICS_POLL_MS * 3)));
    expect(metricCalls(calls).length).toBe(3);
    hidden.mockReturnValue("visible");
    await act(async () => void (await vi.advanceTimersByTimeAsync(METRICS_POLL_MS)));
    expect(metricCalls(calls).length).toBe(4);
    fireEvent.click(screen.getByRole("button", { name: "Auto" }));
    await act(async () => void (await vi.advanceTimersByTimeAsync(METRICS_POLL_MS * 3)));
    expect(metricCalls(calls).length).toBe(4);
  });

  it("never overlaps metrics calls and batches more than 24 ids", async () => {
    vi.useFakeTimers();
    let release: (() => void) | null = null;
    const many = Array.from({ length: 30 }, (_, i) => ({ ...rowB, id: `${String(i).padStart(8, "0")}-5e6f-4a7b-8c9d-0e1f2a3b4c5d`, name: `R${i}` }));
    const { bridge, calls } = fakeBridge({ get_runtimes_metrics: () => new Promise((r) => (release = () => r(ok({ readings: [] })))) });
    render(<Runtimes bridge={bridge} opened={opened({ ...launch, runtimes: many })} />);
    await act(async () => void (await vi.advanceTimersByTimeAsync(METRICS_POLL_MS * 2)));
    expect(metricCalls(calls).length).toBe(1);
    expect((calls[0]?.args.runtime_ids as string[]).length).toBe(24);
    await act(async () => release?.());
    await act(async () => void (await vi.advanceTimersByTimeAsync(0)));
    expect((calls[1]?.args.runtime_ids as string[]).length).toBe(6);
  });

  it("switching workspace calls open_runtimes and replaces everything", async () => {
    const { bridge, calls } = fakeBridge({
      get_runtimes_metrics: () => ok({ readings: [] }),
      open_runtimes: () => ok({ ...launch, workspace_ref: "beta", runtimes: [] }),
    });
    render(<Runtimes bridge={bridge} opened={opened()} />);
    fireEvent.change(screen.getByRole("combobox", { name: "Workspace" }), { target: { value: "beta" } });
    expect(await screen.findByText("No Runtimes in beta.")).toBeTruthy();
    expect(calls.filter((c) => c.name === "open_runtimes")).toEqual([{ name: "open_runtimes", args: { workspace_ref: "beta" } }]);
  });

  it("Start calls start_runtime and the row shows the returned status", async () => {
    const { bridge, calls, contexts } = fakeBridge({
      get_runtimes_metrics: () => ok({ readings: [] }),
      start_runtime: () => ok({ workspace_ref: "acme", action: "start", runtime: { ...rowB, status: "starting" } }),
    });
    render(<Runtimes bridge={bridge} opened={opened()} />);
    fireEvent.click(screen.getByRole("button", { name: "Start Dash" }));
    const badge = await within(rows()[1] as HTMLElement).findByText("starting");
    expect(badge.className).toContain("transitional");
    expect(calls.filter((c) => c.name === "start_runtime")).toEqual([{ name: "start_runtime", args: { workspace_ref: "acme", runtime_id: B } }]);
    await waitFor(() => expect(contexts.at(-1)?.text).toBe("Foundry workspace acme: 2 Runtimes (1 ready, 1 starting)."));
  });

  it("follows a successful action with one metrics poll 2 s later", async () => {
    vi.useFakeTimers();
    const { bridge, calls } = fakeBridge({
      get_runtimes_metrics: () => ok({ readings: [] }),
      start_runtime: () => ok({ runtime: { ...rowB, status: "starting" } }),
    });
    render(<Runtimes bridge={bridge} opened={opened()} />);
    fireEvent.click(screen.getByRole("button", { name: "Auto" })); // isolate the follow-up from Auto
    await act(async () => void (await vi.advanceTimersByTimeAsync(0)));
    fireEvent.click(screen.getByRole("button", { name: "Start Dash" }));
    await act(async () => void (await vi.advanceTimersByTimeAsync(1999)));
    expect(metricCalls(calls).length).toBe(1);
    await act(async () => void (await vi.advanceTimersByTimeAsync(1)));
    expect(metricCalls(calls).length).toBe(2);
  });

  it("Stop asks inline; Confirm calls stop_runtime with confirm_self, Cancel calls nothing", async () => {
    let resolveStop: (() => void) | null = null;
    const { bridge, calls } = fakeBridge({
      get_runtimes_metrics: () => ok({ readings: [] }),
      stop_runtime: () => new Promise((r) => (resolveStop = () => r(ok({ action: "stop", runtime: { ...rowA, status: "stopping" } })))),
    });
    render(<Runtimes bridge={bridge} opened={opened()} />);
    fireEvent.click(screen.getByRole("button", { name: "Stop Notebook" }));
    expect(screen.getByText("Stop Notebook?")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText("Stop Notebook?")).toBeNull();
    expect(calls.filter((c) => c.name === "stop_runtime")).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: "Stop Notebook" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
    expect(await screen.findByText("stopping…")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Stop Notebook" }) as HTMLButtonElement).disabled).toBe(true);
    await act(async () => resolveStop?.());
    expect(await within(rows()[0] as HTMLElement).findByText("stopping")).toBeTruthy();
    expect(calls.filter((c) => c.name === "stop_runtime")).toEqual([
      { name: "stop_runtime", args: { workspace_ref: "acme", runtime_id: A, confirm_self: true } },
    ]);
  });

  it("a failed action shows a dismissable alert and keeps the row", async () => {
    const { bridge } = fakeBridge({
      get_runtimes_metrics: () => ok({ readings: [] }),
      start_runtime: () => fail("this host only allows read-only tools"),
    });
    render(<Runtimes bridge={bridge} opened={opened()} />);
    fireEvent.click(screen.getByRole("button", { name: "Start Dash" }));
    expect((await screen.findByRole("alert")).textContent).toBe("this host only allows read-only tools");
    expect(within(rows()[1] as HTMLElement).getByText("stopped")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Start Dash" }) as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("explains an empty workspace list and a truncated list", () => {
    const { bridge, calls } = fakeBridge({});
    const { unmount } = render(<Runtimes bridge={bridge} opened={opened({ workspaces: [], workspace_ref: "", runtimes: [], count: 0, reason: "You are in no Foundry group." })} />);
    expect(screen.getByText("No Foundry workspaces for this account. You are in no Foundry group.")).toBeTruthy();
    expect(calls).toEqual([]);
    unmount();
    render(<Runtimes bridge={bridge} opened={opened({ ...launch, truncated: true })} />);
    expect(screen.getByText("(list truncated)")).toBeTruthy();
  });
});

describe("Runtimes poll/action races (review CAT-249)", () => {
  it("discards a poll that began before a stop, so the stopping status is not put back", async () => {
    const { ok } = await import("./fakeBridge");
    const { fakeBridge } = await import("./fakeBridge");
    const { Runtimes } = await import("../src/foundry/runtimes/Runtimes");
    const { render, screen, fireEvent, waitFor, cleanup } = await import("@testing-library/preact");
    const id = "3f2b8c1e-5d4a-4e8b-9c7a-1b2c3d4e5f60";
    let release: (v: unknown) => void = () => undefined;
    const slowPoll = new Promise((resolve) => { release = resolve; });
    let polls = 0;
    const { bridge, calls } = fakeBridge({
      get_runtimes_metrics: async () => {
        polls++;
        if (polls === 1) await slowPoll; // the first poll hangs until after the stop lands
        return ok({ workspace_ref: "acme", sampled: 1, readings: [{ runtime_id: id, status: "ready", cpu_millicores: 5, memory_mib: 40, cpus: 1, memory_mb: 2048 }] });
      },
      stop_runtime: () => ok({ workspace_ref: "acme", action: "stop", runtime: { id, name: "site", type: "application", status: "stopping", workspace_ref: "acme" } }),
    });
    render(<Runtimes bridge={bridge} opened={{ workspaces: [{ ref: "acme", name: "Acme" }], workspaceRef: "acme", runtimes: [{ id, name: "site", type: "application", status: "ready", workspaceRef: "acme", supportedTypes: undefined } as never], count: 1, truncated: false }} />);
    await waitFor(() => expect(polls).toBe(1));
    fireEvent.click(screen.getByLabelText("Stop site"));
    fireEvent.click(screen.getByText("Confirm"));
    await waitFor(() => expect(calls.some((c) => c.name === "stop_runtime")).toBe(true));
    await waitFor(() => expect(screen.getByText("stopping")).toBeTruthy());
    release(undefined); // the stale poll now lands with status "ready"
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.getByText("stopping")).toBeTruthy();
    cleanup();
  });
});
