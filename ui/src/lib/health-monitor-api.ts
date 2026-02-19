/**
 * API client for the Health Monitor system.
 */

import { fetchApi } from "@/lib/api/client";
import type {
  HealLogResponse,
  ModuleHealthResponse,
  MonitorListResponse,
  MonitorUpdateRequest,
  MonitorWithSparkline,
  TriggerRunResponse,
} from "@/types/health-monitor";

export async function listMonitors() {
  return fetchApi<MonitorListResponse>("/health-monitor");
}

export async function getMonitor(id: number) {
  return fetchApi<MonitorWithSparkline>(`/health-monitor/${id}`);
}

export async function updateMonitor(id: number, req: MonitorUpdateRequest) {
  return fetchApi<MonitorWithSparkline>(`/health-monitor/${id}`, {
    method: "PATCH",
    body: JSON.stringify(req),
  });
}

export async function triggerMonitor(id: number) {
  return fetchApi<TriggerRunResponse>(`/health-monitor/${id}/trigger`, {
    method: "POST",
  });
}

export async function getHealLog(id: number, limit = 20) {
  return fetchApi<HealLogResponse>(
    `/health-monitor/${id}/heal-log?limit=${limit}`
  );
}

export async function getModuleHealth() {
  return fetchApi<ModuleHealthResponse>("/health-monitor/module-health");
}
