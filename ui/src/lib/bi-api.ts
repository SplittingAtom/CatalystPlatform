/**
 * API client for BI (Business Intelligence) module
 */

import { getSessionId } from "./bi-session";
import { getAuthToken } from "./api";
import type {
  AttachGistRequest,
  AttachGistResponse,
  Chart,
  ChartCreate,
  ChartSchemaResponse,
  ChartUpdate,
  ChartExecuteRequest,
  ChartExecuteResponse,
  ChartPreviewRequest,
  ChartPreviewResponse,
  Dashboard,
  DashboardCreate,
  DashboardUpdate,
  DashboardListResponse,
  DashboardVersion,
  DuplicateDashboardRequest,
  ExecuteAllResponse,
  QuickChartCreate,
  RestoreVersionRequest,
  Template,
  TemplateListResponse,
} from "@/types/bi";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export interface ApiResponse<T> {
  data?: T;
  error?: string;
}

/**
 * Get headers for API requests including session ID and auth token
 */
function getHeaders(): HeadersInit {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    "X-Session-ID": getSessionId(),
  };

  const authToken = getAuthToken();
  if (authToken) {
    headers["Authorization"] = `Bearer ${authToken}`;
  }

  return headers;
}

/**
 * Generic fetch wrapper for BI API
 */
async function fetchBiApi<T>(
  endpoint: string,
  options?: RequestInit
): Promise<ApiResponse<T>> {
  try {
    const response = await fetch(`${API_BASE}${endpoint}`, {
      ...options,
      headers: {
        ...getHeaders(),
        ...options?.headers,
      },
    });

    if (!response.ok) {
      const error = await response.text();
      return { error: error || `HTTP ${response.status}` };
    }

    const data = await response.json();
    return { data };
  } catch (error) {
    return { error: String(error) };
  }
}

// ============================================================================
// Dashboard API
// ============================================================================

/**
 * List all dashboards for the current user
 */
export async function listDashboards(params?: {
  includeTemplates?: boolean;
  limit?: number;
  offset?: number;
}): Promise<ApiResponse<DashboardListResponse>> {
  const searchParams = new URLSearchParams();
  if (params?.includeTemplates) {
    searchParams.set("include_templates", "true");
  }
  if (params?.limit) {
    searchParams.set("limit", String(params.limit));
  }
  if (params?.offset) {
    searchParams.set("offset", String(params.offset));
  }

  const query = searchParams.toString();
  return fetchBiApi<DashboardListResponse>(
    `/bi/dashboards${query ? `?${query}` : ""}`
  );
}

/**
 * Create a new dashboard
 */
export async function createDashboard(
  dashboard: DashboardCreate
): Promise<ApiResponse<Dashboard>> {
  return fetchBiApi<Dashboard>("/bi/dashboards", {
    method: "POST",
    body: JSON.stringify(dashboard),
  });
}

/**
 * Get a dashboard by ID
 */
export async function getDashboard(
  dashboardId: string
): Promise<ApiResponse<Dashboard>> {
  return fetchBiApi<Dashboard>(`/bi/dashboards/${dashboardId}`);
}

/**
 * Update a dashboard
 */
export async function updateDashboard(
  dashboardId: string,
  update: DashboardUpdate
): Promise<ApiResponse<Dashboard>> {
  return fetchBiApi<Dashboard>(`/bi/dashboards/${dashboardId}`, {
    method: "PUT",
    body: JSON.stringify(update),
  });
}

/**
 * Delete a dashboard
 */
export async function deleteDashboard(
  dashboardId: string
): Promise<ApiResponse<{ success: boolean; message: string }>> {
  return fetchBiApi<{ success: boolean; message: string }>(
    `/bi/dashboards/${dashboardId}`,
    { method: "DELETE" }
  );
}

/**
 * Duplicate a dashboard
 */
export async function duplicateDashboard(
  dashboardId: string,
  request?: DuplicateDashboardRequest
): Promise<ApiResponse<Dashboard>> {
  return fetchBiApi<Dashboard>(`/bi/dashboards/${dashboardId}/duplicate`, {
    method: "POST",
    body: JSON.stringify(request || {}),
  });
}

// ============================================================================
// Dashboard Version API
// ============================================================================

/**
 * Get version history for a dashboard
 */
export async function getDashboardVersions(
  dashboardId: string,
  limit?: number
): Promise<ApiResponse<DashboardVersion[]>> {
  const params = limit ? `?limit=${limit}` : "";
  return fetchBiApi<DashboardVersion[]>(
    `/bi/dashboards/${dashboardId}/versions${params}`
  );
}

/**
 * Restore a dashboard to a specific version
 */
export async function restoreDashboardVersion(
  dashboardId: string,
  version: number,
  request?: RestoreVersionRequest
): Promise<ApiResponse<Dashboard>> {
  return fetchBiApi<Dashboard>(
    `/bi/dashboards/${dashboardId}/versions/${version}/restore`,
    {
      method: "POST",
      body: JSON.stringify(request || { version }),
    }
  );
}

// ============================================================================
// Chart API
// ============================================================================

/**
 * Create a new chart in a dashboard
 */
export async function createChart(
  dashboardId: string,
  chart: ChartCreate
): Promise<ApiResponse<Chart>> {
  return fetchBiApi<Chart>(`/bi/dashboards/${dashboardId}/charts`, {
    method: "POST",
    body: JSON.stringify(chart),
  });
}

/**
 * List all charts in a dashboard
 */
export async function listCharts(
  dashboardId: string
): Promise<ApiResponse<Chart[]>> {
  return fetchBiApi<Chart[]>(`/bi/dashboards/${dashboardId}/charts`);
}

/**
 * Get a chart by ID
 */
export async function getChart(chartId: string): Promise<ApiResponse<Chart>> {
  return fetchBiApi<Chart>(`/bi/charts/${chartId}`);
}

/**
 * Update a chart
 */
export async function updateChart(
  chartId: string,
  update: ChartUpdate
): Promise<ApiResponse<Chart>> {
  return fetchBiApi<Chart>(`/bi/charts/${chartId}`, {
    method: "PUT",
    body: JSON.stringify(update),
  });
}

/**
 * Delete a chart
 */
export async function deleteChart(
  chartId: string
): Promise<ApiResponse<{ success: boolean; message: string }>> {
  return fetchBiApi<{ success: boolean; message: string }>(
    `/bi/charts/${chartId}`,
    { method: "DELETE" }
  );
}

/**
 * Attach a gist to a chart as its data source
 */
export async function attachGistToChart(
  chartId: string,
  request: AttachGistRequest
): Promise<ApiResponse<AttachGistResponse>> {
  return fetchBiApi<AttachGistResponse>(`/bi/charts/${chartId}/attach-gist`, {
    method: "POST",
    body: JSON.stringify(request),
  });
}

/**
 * Get the schema of a chart's data source
 */
export async function getChartSchema(
  chartId: string
): Promise<ApiResponse<ChartSchemaResponse>> {
  return fetchBiApi<ChartSchemaResponse>(`/bi/charts/${chartId}/schema`);
}

/**
 * Create a quick chart (for drag-drop)
 */
export async function createQuickChart(
  dashboardId: string,
  request: QuickChartCreate
): Promise<ApiResponse<Chart>> {
  return fetchBiApi<Chart>(`/bi/dashboards/${dashboardId}/charts/quick`, {
    method: "POST",
    body: JSON.stringify(request),
  });
}

// ============================================================================
// Chart Execution API
// ============================================================================

/**
 * Execute a chart's query
 */
export async function executeChart(
  chartId: string,
  request?: ChartExecuteRequest
): Promise<ApiResponse<ChartExecuteResponse>> {
  return fetchBiApi<ChartExecuteResponse>(`/bi/charts/${chartId}/execute`, {
    method: "POST",
    body: JSON.stringify(request || {}),
  });
}

/**
 * Preview a chart query without saving
 */
export async function previewChart(
  request: ChartPreviewRequest
): Promise<ApiResponse<ChartPreviewResponse>> {
  return fetchBiApi<ChartPreviewResponse>("/bi/charts/preview", {
    method: "POST",
    body: JSON.stringify(request),
  });
}

/**
 * Execute all charts in a dashboard
 */
export async function executeAllCharts(
  dashboardId: string,
  filterValues?: Record<string, unknown>
): Promise<ApiResponse<ExecuteAllResponse>> {
  return fetchBiApi<ExecuteAllResponse>(
    `/bi/dashboards/${dashboardId}/execute-all`,
    {
      method: "POST",
      body: JSON.stringify(filterValues ? { filter_values: filterValues } : {}),
    }
  );
}

// ============================================================================
// Template API
// ============================================================================

/**
 * List available templates
 */
export async function listTemplates(params?: {
  category?: string;
  tags?: string[];
}): Promise<ApiResponse<TemplateListResponse>> {
  const searchParams = new URLSearchParams();
  if (params?.category) {
    searchParams.set("category", params.category);
  }
  if (params?.tags && params.tags.length > 0) {
    searchParams.set("tags", params.tags.join(","));
  }

  const query = searchParams.toString();
  return fetchBiApi<TemplateListResponse>(
    `/bi/templates${query ? `?${query}` : ""}`
  );
}

/**
 * Get a template by ID
 */
export async function getTemplate(
  templateId: string
): Promise<ApiResponse<Template>> {
  return fetchBiApi<Template>(`/bi/templates/${templateId}`);
}

// ============================================================================
// Filter Options API
// ============================================================================

export interface FilterOptionsRequest {
  field: string;
  data_source?: Record<string, unknown>;
  limit?: number;
}

export interface FilterOptionsResponse {
  field: string;
  options: unknown[];
  total_count: number;
}

/**
 * Get distinct values for a filter dropdown
 */
export async function getFilterOptions(
  dashboardId: string,
  field: string,
  dataSource?: Record<string, unknown>,
  limit?: number
): Promise<ApiResponse<FilterOptionsResponse>> {
  return fetchBiApi<FilterOptionsResponse>(
    `/bi/dashboards/${dashboardId}/filter-options`,
    {
      method: "POST",
      body: JSON.stringify({
        field,
        data_source: dataSource,
        limit: limit ?? 100,
      }),
    }
  );
}

// ============================================================================
// Health Check
// ============================================================================

/**
 * Check BI module health
 */
export async function getBiHealth(): Promise<
  ApiResponse<{ status: string; database: string }>
> {
  return fetchBiApi<{ status: string; database: string }>("/bi/health");
}
