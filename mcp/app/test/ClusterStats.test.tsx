import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ClusterStats } from "../src/foundry/stats/ClusterStats";
import { AUTO_REFRESH_MS, capacityOf } from "../src/foundry/stats/model";
import { fail, fakeBridge, ok } from "./fakeBridge";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const launch = {
  metrics_available: true,
  nodes: { ready: 4, total: 4 },
  cpu: { used: 12.3, total: 32, unit: "cores", percent: 38 },
  memory: { used: 41, total: 128, unit: "GiB", percent: 32 },
  volumes: { count: 13, provisioned_gib: 260 },
};
const busier = { ...launch, nodes: { ready: 3, total: 4 }, cpu: { used: 30, total: 32, unit: "cores", percent: 94 } };

function tile(label: string) {
  return screen.getByRole("region", { name: label });
}

describe("ClusterStats", () => {
  it("renders the figures from the launch result and publishes model context", async () => {
    const { bridge, calls, contexts } = fakeBridge({});
    render(<ClusterStats bridge={bridge} capacity={capacityOf(launch)} />);
    expect(tile("Nodes").textContent).toContain("4 / 4");
    expect(tile("Nodes").textContent).toContain("all ready");
    expect(tile("CPU").textContent).toContain("12.3 / 32 cores");
    expect(tile("Memory").textContent).toContain("41 / 128 GiB");
    expect(tile("Volumes").textContent).toContain("13");
    expect(tile("Volumes").textContent).toContain("260 GiB provisioned");
    expect(screen.getByText(/^updated \d\d:\d\d:\d\d$/)).toBeTruthy();
    await waitFor(() => expect(contexts.length).toBe(1));
    expect(contexts[0]?.text).toBe("Foundry cluster: 4 of 4 nodes ready, CPU 12.3 of 32 cores (38%), memory 41 of 128 GiB (32%), 13 volumes (260 GiB provisioned).");
    expect(contexts[0]?.structuredContent).toMatchObject({ metrics_available: true, volumes: { count: 13, provisioned_gib: 260 } });
    expect(calls).toEqual([]);
  });

  it("refreshes through open_cluster_stats exactly once and re-renders", async () => {
    const { bridge, calls, contexts } = fakeBridge({ open_cluster_stats: () => ok(busier) });
    render(<ClusterStats bridge={bridge} capacity={capacityOf(launch)} />);
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(await screen.findByText("1 down")).toBeTruthy();
    expect(calls).toEqual([{ name: "open_cluster_stats", args: {} }]);
    const fill = tile("CPU").querySelector(".fill") as HTMLElement;
    expect(fill.className).toContain("danger");
    expect(fill.style.width).toBe("94%");
    await waitFor(() => expect(contexts.length).toBe(2));
    expect(contexts[1]?.text).toContain("3 of 4 nodes ready");
  });

  it("shows a failed refresh as an alert and keeps the last good figures", async () => {
    const { bridge, contexts } = fakeBridge({ open_cluster_stats: () => fail("compute is unreachable (HTTP 502)") });
    render(<ClusterStats bridge={bridge} capacity={capacityOf(launch)} />);
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect((await screen.findByRole("alert")).textContent).toBe("compute is unreachable (HTTP 502)");
    expect(tile("CPU").textContent).toContain("12.3 / 32 cores");
    expect(contexts.length).toBe(1); // failures publish nothing
  });

  it("renders missing fields as a dash and colours the gauge", () => {
    const { bridge } = fakeBridge({});
    render(<ClusterStats bridge={bridge} capacity={capacityOf({ metrics_available: true, memory: { percent: 80 } })} />);
    expect(tile("Nodes").textContent).toContain("— / —");
    expect(tile("Volumes").textContent).toContain("—");
    expect((tile("Memory").querySelector(".fill") as HTMLElement).className).toContain("warn");
    expect(tile("CPU").querySelector(".fill")).toBeNull();
  });

  it("says plainly when compute has no metrics", () => {
    const { bridge } = fakeBridge({});
    render(<ClusterStats bridge={bridge} capacity={capacityOf({ metrics_available: false })} />);
    expect(screen.getByText("Capacity data is unavailable: compute reported no nodes (its metrics source is probably down).")).toBeTruthy();
    expect(screen.queryByRole("region", { name: "CPU" })).toBeNull();
  });

  it("auto-refreshes every interval while on, skips while a call is in flight, and stops when off", async () => {
    vi.useFakeTimers();
    let pending: ((v: ReturnType<typeof ok>) => void) | null = null;
    const { bridge, calls } = fakeBridge({ open_cluster_stats: () => new Promise((r) => (pending = r)) });
    render(<ClusterStats bridge={bridge} capacity={capacityOf(launch)} />);
    const auto = screen.getByRole("button", { name: "Auto" });
    fireEvent.click(auto);
    expect(auto.getAttribute("aria-pressed")).toBe("true");
    await act(async () => void (await vi.advanceTimersByTimeAsync(AUTO_REFRESH_MS)));
    expect(calls.length).toBe(1);
    await act(async () => void (await vi.advanceTimersByTimeAsync(AUTO_REFRESH_MS))); // first call still in flight: skipped
    expect(calls.length).toBe(1);
    await act(async () => pending?.(ok(busier)));
    await act(async () => void (await vi.advanceTimersByTimeAsync(AUTO_REFRESH_MS)));
    expect(calls.length).toBe(2);
    await act(async () => pending?.(ok(busier)));
    fireEvent.click(auto);
    await act(async () => void (await vi.advanceTimersByTimeAsync(AUTO_REFRESH_MS * 3)));
    expect(calls.length).toBe(2);
  });

  it("skips auto ticks while the document is hidden", async () => {
    vi.useFakeTimers();
    const hidden = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    const { bridge, calls } = fakeBridge({ open_cluster_stats: () => ok(launch) });
    render(<ClusterStats bridge={bridge} capacity={capacityOf(launch)} />);
    fireEvent.click(screen.getByRole("button", { name: "Auto" }));
    await act(async () => void (await vi.advanceTimersByTimeAsync(AUTO_REFRESH_MS * 2)));
    expect(calls.length).toBe(0);
    hidden.mockReturnValue("visible");
    await act(async () => void (await vi.advanceTimersByTimeAsync(AUTO_REFRESH_MS)));
    expect(calls.length).toBe(1);
    hidden.mockRestore();
  });
});
