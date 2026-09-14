import { describe, it, expect, vi, beforeEach } from "vitest";
import type {
  HealthMonitor,
  HealLogEntry,
  MonitorListResponse,
  MonitorWithSparkline,
  SparklineBar,
  TriggerRunResponse,
  HealLogResponse,
  ModuleHealthResponse,
  MonitorStatus,
  MonitorEventResult,
  HealActionStatus,
  SparklineBarStatus,
} from "@/types/health-monitor";

// ---------------------------------------------------------------------------
// Type-level tests — ensure TypeScript interfaces are consistent
// ---------------------------------------------------------------------------

describe("health-monitor types", () => {
  it("MonitorStatus literal union covers all values", () => {
    const statuses: MonitorStatus[] = ["passing", "failing", "unknown", "paused"];
    expect(statuses).toHaveLength(4);
  });

  it("MonitorEventResult literal union", () => {
    const results: MonitorEventResult[] = ["pass", "fail"];
    expect(results).toHaveLength(2);
  });

  it("HealActionStatus literal union", () => {
    const statuses: HealActionStatus[] = ["success", "failure", "skipped"];
    expect(statuses).toHaveLength(3);
  });

  it("SparklineBarStatus literal union", () => {
    const statuses: SparklineBarStatus[] = ["pass", "fail", "mixed", "no_data"];
    expect(statuses).toHaveLength(4);
  });

  it("HealthMonitor interface has required fields", () => {
    const monitor: HealthMonitor = {
      id: 1,
      check_key: "api_liveness",
      display_name: "API Liveness",
      description: null,
      enabled: true,
      cron_expression: "*/5 * * * *",
      consecutive_failure_threshold: 3,
      heal_cooldown_seconds: 300,
      max_heals_per_hour: 5,
      config_overrides: {},
      current_status: "passing",
      last_run_at: null,
      last_heal_at: null,
      consecutive_failures: 0,
      heal_count_this_hour: 0,
      created_at: null,
      updated_at: null,
    };
    expect(monitor.id).toBe(1);
    expect(monitor.check_key).toBe("api_liveness");
    expect(monitor.current_status).toBe("passing");
  });

  it("SparklineBar interface", () => {
    const bar: SparklineBar = {
      bucket_start: "2026-02-18T10:00:00Z",
      pass_count: 5,
      fail_count: 0,
      total_checks: 5,
      status: "pass",
    };
    expect(bar.status).toBe("pass");
    expect(bar.pass_count).toBe(5);
  });

  it("MonitorWithSparkline combines monitor and sparkline", () => {
    const mws: MonitorWithSparkline = {
      monitor: {
        id: 1,
        check_key: "test",
        display_name: "Test",
        description: null,
        enabled: true,
        cron_expression: "*/5 * * * *",
        consecutive_failure_threshold: 3,
        heal_cooldown_seconds: 300,
        max_heals_per_hour: 5,
        config_overrides: {},
        current_status: "passing",
        last_run_at: null,
        last_heal_at: null,
        consecutive_failures: 0,
        heal_count_this_hour: 0,
        created_at: null,
        updated_at: null,
      },
      sparkline: [],
      uptime_percentage: 99.5,
    };
    expect(mws.uptime_percentage).toBe(99.5);
    expect(mws.sparkline).toHaveLength(0);
  });

  it("MonitorListResponse structure", () => {
    const resp: MonitorListResponse = {
      monitors: [],
      summary: { passing: 1, failing: 0, unknown: 0, paused: 0 },
    };
    expect(resp.summary.passing).toBe(1);
  });

  it("TriggerRunResponse structure", () => {
    const resp: TriggerRunResponse = {
      monitor_id: 1,
      check_key: "api_liveness",
      result: "pass",
      message: "OK",
      duration_ms: 42,
      pass_count: 1,
      fail_count: 0,
      details: {},
    };
    expect(resp.result).toBe("pass");
    expect(resp.duration_ms).toBe(42);
  });

  it("HealLogEntry structure", () => {
    const entry: HealLogEntry = {
      id: 1,
      monitor_id: 1,
      attempted_at: "2026-02-18T10:00:00Z",
      action: "heal_api_liveness",
      status: "success",
      details: {},
      error_message: null,
    };
    expect(entry.status).toBe("success");
    expect(entry.error_message).toBeNull();
  });

  it("HealLogResponse structure", () => {
    const resp: HealLogResponse = {
      entries: [],
      total_count: 0,
    };
    expect(resp.total_count).toBe(0);
  });

  it("ModuleHealthResponse structure", () => {
    const resp: ModuleHealthResponse = {
      status: "healthy",
      database: "connected",
      scheduler: { running: true },
    };
    expect(resp.status).toBe("healthy");
    expect(resp.scheduler.running).toBe(true);
  });
});

// ---------------------------------------------------------------------------
// API client tests with mocked fetchApi
// ---------------------------------------------------------------------------

vi.mock("@/lib/api/client", () => ({
  fetchApi: vi.fn(),
}));

import { fetchApi } from "@/lib/api/client";
import {
  listMonitors,
  getMonitor,
  updateMonitor,
  triggerMonitor,
  getHealLog,
  getModuleHealth,
} from "@/lib/health-monitor-api";

const mockFetchApi = vi.mocked(fetchApi);

describe("health-monitor-api client", () => {
  beforeEach(() => {
    mockFetchApi.mockReset();
  });

  it("listMonitors calls GET /health-monitor", async () => {
    const mockResp: MonitorListResponse = { monitors: [], summary: {} };
    mockFetchApi.mockResolvedValue(mockResp as never);

    const result = await listMonitors();
    expect(mockFetchApi).toHaveBeenCalledWith("/health-monitor");
    expect(result).toEqual(mockResp);
  });

  it("getMonitor calls GET /health-monitor/:id", async () => {
    const mockResp = { monitor: {}, sparkline: [], uptime_percentage: null };
    mockFetchApi.mockResolvedValue(mockResp as never);

    await getMonitor(42);
    expect(mockFetchApi).toHaveBeenCalledWith("/health-monitor/42");
  });

  it("updateMonitor calls PATCH /health-monitor/:id", async () => {
    mockFetchApi.mockResolvedValue({});

    await updateMonitor(1, { enabled: false });
    expect(mockFetchApi).toHaveBeenCalledWith("/health-monitor/1", {
      method: "PATCH",
      body: JSON.stringify({ enabled: false }),
    });
  });

  it("triggerMonitor calls POST /health-monitor/:id/trigger", async () => {
    mockFetchApi.mockResolvedValue({});

    await triggerMonitor(5);
    expect(mockFetchApi).toHaveBeenCalledWith("/health-monitor/5/trigger", {
      method: "POST",
    });
  });

  it("getHealLog calls GET with default limit", async () => {
    mockFetchApi.mockResolvedValue({ entries: [], total_count: 0 } as never);

    await getHealLog(1);
    expect(mockFetchApi).toHaveBeenCalledWith(
      "/health-monitor/1/heal-log?limit=20"
    );
  });

  it("getHealLog calls GET with custom limit", async () => {
    mockFetchApi.mockResolvedValue({ entries: [], total_count: 0 } as never);

    await getHealLog(1, 50);
    expect(mockFetchApi).toHaveBeenCalledWith(
      "/health-monitor/1/heal-log?limit=50"
    );
  });

  it("getModuleHealth calls GET /health-monitor/module-health", async () => {
    const mockResp: ModuleHealthResponse = {
      status: "healthy",
      database: "connected",
      scheduler: { running: true },
    };
    mockFetchApi.mockResolvedValue(mockResp as never);

    const result = await getModuleHealth();
    expect(mockFetchApi).toHaveBeenCalledWith(
      "/health-monitor/module-health"
    );
    expect(result).toEqual(mockResp);
  });
});
