import { describe, expect, it } from "vitest";
import { capacityOf, capacityText, clockTime, levelOf, statsContext } from "../src/foundry/stats/model";

const full = {
  metrics_available: true,
  nodes: { ready: 4, total: 4 },
  cpu: { used: 12.34, total: 32, unit: "cores", percent: 38.4 },
  memory: { used: 41, total: 128, unit: "GiB", percent: 32 },
  volumes: { count: 13, provisioned_gib: 260 },
};

describe("capacityOf", () => {
  it("keeps every valid field", () => {
    expect(capacityOf(full)).toEqual({
      metricsAvailable: true,
      nodes: { ready: 4, total: 4 },
      cpu: { used: 12.34, total: 32, unit: "cores", percent: 38.4 },
      memory: { used: 41, total: 128, unit: "GiB", percent: 32 },
      volumes: { count: 13, provisionedGib: 260 },
    });
  });
  it("drops hostile fields and clamps percent, never throwing", () => {
    const c = capacityOf({
      metrics_available: "yes",
      nodes: { ready: -1, total: 2.5 },
      cpu: { used: Number.NaN, total: Infinity, unit: "<script>", percent: 140 },
      memory: { used: "4", total: -3, unit: "x".repeat(17), percent: -5 },
      volumes: { count: "13", provisioned_gib: -1 },
    });
    expect(c).toEqual({ metricsAvailable: false, nodes: {}, cpu: { percent: 100 }, memory: { percent: 0 }, volumes: {} });
    for (const junk of [null, undefined, 3, "x", [], { nodes: [1], cpu: null, memory: [] }]) {
      expect(capacityOf(junk)).toEqual({ metricsAvailable: false, nodes: {}, cpu: {}, memory: {}, volumes: {} });
    }
  });
});

describe("capacityText", () => {
  it("summarises a full result", () => {
    expect(capacityText(capacityOf(full))).toBe(
      "Foundry cluster: 4 of 4 nodes ready, CPU 12.3 of 32 cores (38%), memory 41 of 128 GiB (32%), 13 volumes (260 GiB provisioned).",
    );
  });
  it("adapts to missing figures", () => {
    expect(capacityText(capacityOf({ metrics_available: true, nodes: { total: 3 }, cpu: { percent: 50 }, volumes: { provisioned_gib: 10 } })))
      .toBe("Foundry cluster: 3 nodes, CPU 50%, 10 GiB provisioned.");
    expect(capacityText(capacityOf({ metrics_available: true }))).toBe("Foundry cluster: no capacity figures were reported.");
    expect(capacityText(capacityOf({ metrics_available: false }))).toContain("unavailable");
  });
});

describe("statsContext", () => {
  it("carries the snake_case projection and the summary", () => {
    const at = new Date("2026-11-10T12:04:31Z");
    const ctx = statsContext(capacityOf(full), at);
    expect(ctx.structuredContent).toEqual({
      nodes: { ready: 4, total: 4 },
      cpu: { used: 12.34, total: 32, unit: "cores", percent: 38.4 },
      memory: { used: 41, total: 128, unit: "GiB", percent: 32 },
      volumes: { count: 13, provisioned_gib: 260 },
      metrics_available: true,
      updated_at: "2026-11-10T12:04:31.000Z",
    });
    expect(ctx.text).toContain("4 of 4 nodes ready");
  });
});

describe("helpers", () => {
  it("levels and clock time", () => {
    expect([levelOf(74.9), levelOf(75), levelOf(89), levelOf(90), levelOf(100)]).toEqual(["", "warn", "warn", "danger", "danger"]);
    expect(clockTime(new Date(2026, 10, 10, 9, 4, 1))).toBe("09:04:01");
  });
});
