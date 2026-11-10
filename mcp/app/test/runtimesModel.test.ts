import { describe, expect, it } from "vitest";
import {
  batches, canStart, canStop, cpuText, lifecycleRuntimeOf, memText, mergeReadings, openedOf, percent, readingsOf,
  runtimesContext, runtimesOf, statusClass, summaryText, type Runtime,
} from "../src/foundry/runtimes/model";

const A = "3f2b1c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";
const B = "4f2b1c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";

const rowA = {
  id: A, name: "Notebook", slug: "notebook", type: "development", status: "ready", workspace_ref: "acme",
  project_ref: "acme/ml", container: "JupyterLab", container_slug: "jupyterlab", cpus: 1, memory_mb: 2048, mine: true,
};
const rowB = { id: B, name: "Dash", type: "application", status: "stopped", workspace_ref: "acme", cpus: 2, memory_mb: 4096 };

describe("openedOf", () => {
  it("keeps every valid field", () => {
    const o = openedOf({ workspaces: [{ ref: "acme", name: "Acme" }, { ref: "beta" }], workspace_ref: "acme", runtimes: [rowA, rowB], count: 2, identity: "member" });
    expect(o).toMatchObject({ workspaceRef: "acme", count: 2, truncated: false, identity: "member" });
    expect(o?.workspaces).toEqual([{ ref: "acme", name: "Acme" }, { ref: "beta", name: "beta" }]);
    expect(o?.runtimes[0]).toEqual({
      id: A, name: "Notebook", type: "development", status: "ready", workspaceRef: "acme", projectRef: "acme/ml",
      container: "JupyterLab", containerSlug: "jupyterlab", cpus: 1, memoryMb: 2048, mine: true,
    });
    expect(o?.runtimes[1]?.mine).toBe(false);
  });

  it("returns null for a non-object and drops hostile fields without throwing", () => {
    expect(openedOf(null)).toBeNull();
    expect(openedOf([1])).toBeNull();
    expect(openedOf("x")).toBeNull();
    const o = openedOf({
      workspaces: [{ ref: "../etc" }, { ref: "ok", name: "x".repeat(201) }, null, 3],
      workspace_ref: "UPPER", count: -1, truncated: "yes", identity: "root", reason: "  no\u0007 groups  ",
      runtimes: [
        { id: "not-a-uuid", name: "x", status: "ready" },
        { id: A.toUpperCase(), name: "x", status: "ready" },
        { id: A, name: "\u0000\u0001", status: "ready" },
        { id: B, name: "Bad\nName", status: "<b>", type: "Dev!", project_ref: "acme/../../x/y", container_slug: "-x",
          cpus: -1, memory_mb: 1.5, mine: "true", status_message: 42 },
      ],
    });
    expect(o).toEqual({
      workspaces: [{ ref: "ok", name: "ok" }], workspaceRef: "", count: 1, truncated: false, reason: "no groups",
      runtimes: [{ id: B, name: "BadName", status: "unknown", mine: false }],
    });
  });

  it("caps names at 200 characters and project refs at the workspace/repo shape", () => {
    expect(runtimesOf({ runtimes: [{ ...rowA, name: "n".repeat(201) }] })).toEqual([]);
    expect(runtimesOf({ runtimes: [{ ...rowA, project_ref: "acme" }] })[0]?.projectRef).toBeUndefined();
  });
});

describe("readingsOf / lifecycleRuntimeOf", () => {
  it("keeps valid readings and drops hostile ones", () => {
    expect(readingsOf({ readings: [
      { runtime_id: A, status: "ready", cpu_millicores: 123, memory_mib: 412, cpus: 1, memory_mb: 2048, sampled_at: "x" },
      { runtime_id: B, status: "BAD", cpu_millicores: Number.NaN, memory_mib: -1, error: "metrics-server down" },
      { runtime_id: "nope" }, "x",
    ] })).toEqual([
      { runtimeId: A, status: "ready", cpuMillicores: 123, memoryMib: 412, cpus: 1, memoryMb: 2048 },
      { runtimeId: B, error: "metrics-server down" },
    ]);
    expect(readingsOf(undefined)).toEqual([]);
    expect(readingsOf({ readings: "x" })).toEqual([]);
  });
  it("reads the lifecycle runtime or null", () => {
    expect(lifecycleRuntimeOf({ runtime: { ...rowB, status: "starting" }, action: "start" })?.status).toBe("starting");
    expect(lifecycleRuntimeOf({ runtime: { id: "x" } })).toBeNull();
    expect(lifecycleRuntimeOf(null)).toBeNull();
  });
});

describe("lifecycle rules and meters", () => {
  it("offers Start for stopped/paused and Stop for ready only", () => {
    expect(["stopped", "paused"].every(canStart)).toBe(true);
    expect(["ready", "starting", "error", "unknown"].some(canStart)).toBe(false);
    expect(canStop("ready")).toBe(true);
    expect(["stopped", "stopping", "paused", "error"].some(canStop)).toBe(false);
  });
  it("classes statuses", () => {
    expect(statusClass("ready")).toBe("status-ready");
    expect(statusClass("paused")).toBe("status-paused");
    expect(statusClass("stopping")).toBe("status-stopping transitional");
    expect(statusClass("error")).toBe("status-error");
    expect(statusClass("weird")).toBe("status-other");
  });
  it("clamps percent and refuses unusable limits", () => {
    expect(percent(50, 200)).toBe(25);
    expect(percent(300, 200)).toBe(100);
    expect(percent(-5, 200)).toBe(0);
    expect(percent(5, 0)).toBeUndefined();
    expect(percent(undefined, 10)).toBeUndefined();
    expect(percent(5, undefined)).toBeUndefined();
    expect(percent(Number.NaN, 10)).toBeUndefined();
  });
  it("formats CPU and memory with fallbacks to the row's limits", () => {
    const rt = runtimesOf({ runtimes: [rowA] })[0] as Runtime;
    expect(cpuText(rt)).toBe("—");
    const live = { ...rt, live: { cpuMillicores: 123.4, memoryMib: 412 } };
    expect(cpuText(live)).toBe("123 m / 1000 m");
    expect(memText(live)).toBe("412 / 2048 MB");
    expect(cpuText({ ...rt, live: { cpuMillicores: 5, cpus: 2 } })).toBe("5 m / 2000 m");
    expect(memText({ ...rt, live: { memoryMib: 5, error: "boom" } })).toBe("—");
  });
});

describe("mergeReadings", () => {
  it("attaches readings immutably and lets their status win", () => {
    const rows = runtimesOf({ runtimes: [rowA, rowB] });
    const snapshot = JSON.stringify(rows);
    const merged = mergeReadings(rows, [{ runtimeId: A, status: "stopping", cpuMillicores: 10 }]);
    expect(merged[0]).toMatchObject({ id: A, status: "stopping", live: { cpuMillicores: 10 } });
    expect(merged[1]).toBe(rows[1]);
    expect(merged).not.toBe(rows);
    expect(JSON.stringify(rows)).toBe(snapshot);
    expect(mergeReadings(rows, [{ runtimeId: B }])[1]?.status).toBe("stopped");
  });
});

describe("summary and context", () => {
  const rows = runtimesOf({ runtimes: [rowA, rowB, { ...rowB, id: "5f2b1c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d" }] });
  it("summarises by status", () => {
    expect(summaryText("acme", rows)).toBe("Foundry workspace acme: 3 Runtimes (2 stopped, 1 ready).");
    expect(summaryText("acme", rows.slice(0, 1))).toBe("Foundry workspace acme: 1 Runtime (1 ready).");
    expect(summaryText("acme", [])).toBe("Foundry workspace acme: no Runtimes.");
    expect(summaryText("", [])).toBe("Foundry: no workspaces for this account.");
  });
  it("adds live totals after a poll and caps the listed runtimes", () => {
    const merged = mergeReadings(rows, [{ runtimeId: A, cpuMillicores: 250, memoryMib: 1024 }]);
    const c = runtimesContext("acme", merged, { live: true });
    expect(c.text).toBe("Foundry workspace acme: 3 Runtimes (2 stopped, 1 ready); live: 0.3 of 1 cores, 1 of 2 GB in use across 1 running.");
    expect(c.structuredContent).toMatchObject({ workspace_ref: "acme", count: 3, by_status: { ready: 1, stopped: 2 }, live: { running: 1 } });
    expect(c.structuredContent.runtimes[0]).toEqual({ id: A, name: "Notebook", type: "development", status: "ready" });
    const many = Array.from({ length: 60 }, (_, i) => ({ ...rows[0] as Runtime, id: `${i}` }));
    expect(runtimesContext("acme", many).structuredContent.runtimes.length).toBe(50);
    expect(runtimesContext("acme", many).structuredContent.live).toBeUndefined();
  });
  it("batches ids", () => {
    expect(batches([1, 2, 3, 4, 5], 2)).toEqual([[1, 2], [3, 4], [5]]);
    expect(batches([], 24)).toEqual([]);
  });
});
