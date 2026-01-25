/**
 * API client for Functions module
 */

import { getAuthToken } from "./api";
import type {
  Function,
  FunctionCreate,
  FunctionUpdate,
  FunctionListFilters,
  FunctionListResponse,
  FunctionVersion,
  FunctionExecution,
  FunctionInvokeRequest,
  FunctionInvokeResponse,
  FunctionValidateRequest,
  FunctionValidateResponse,
  PlaygroundExecuteRequest,
  PlaygroundParseRequest,
  PlaygroundParseResponse,
} from "@/types/functions";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export interface ApiResponse<T> {
  data?: T;
  error?: string;
}

/**
 * Get headers for API requests including auth token
 */
function getHeaders(): HeadersInit {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };

  const authToken = getAuthToken();
  if (authToken) {
    headers["Authorization"] = `Bearer ${authToken}`;
  }

  return headers;
}

/**
 * Generic fetch wrapper for Functions API
 */
async function fetchFunctionsApi<T>(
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
      try {
        const parsed = JSON.parse(error);
        return { error: parsed.detail || `HTTP ${response.status}` };
      } catch {
        return { error: error || `HTTP ${response.status}` };
      }
    }

    const data = await response.json();
    return { data };
  } catch (error) {
    return { error: String(error) };
  }
}

// ============================================================================
// Function CRUD
// ============================================================================

/**
 * List functions with filters
 */
export async function listFunctions(
  filters?: Partial<FunctionListFilters>
): Promise<ApiResponse<FunctionListResponse>> {
  const searchParams = new URLSearchParams();

  if (filters?.scope) {
    searchParams.set("scope", filters.scope);
  }
  if (filters?.status) {
    searchParams.set("status", filters.status);
  }
  if (filters?.search) {
    searchParams.set("search", filters.search);
  }
  if (filters?.page) {
    searchParams.set("page", String(filters.page));
  }
  if (filters?.limit) {
    searchParams.set("limit", String(filters.limit));
  }
  if (filters?.sort_by) {
    searchParams.set("sort_by", filters.sort_by);
  }
  if (filters?.sort_order) {
    searchParams.set("sort_order", filters.sort_order);
  }

  const query = searchParams.toString();
  return fetchFunctionsApi<FunctionListResponse>(
    `/functions${query ? `?${query}` : ""}`
  );
}

/**
 * Create a new function
 */
export async function createFunction(
  func: FunctionCreate
): Promise<ApiResponse<Function>> {
  return fetchFunctionsApi<Function>("/functions", {
    method: "POST",
    body: JSON.stringify(func),
  });
}

/**
 * Get a function by ID
 */
export async function getFunction(
  functionId: string
): Promise<ApiResponse<Function>> {
  return fetchFunctionsApi<Function>(`/functions/${functionId}`);
}

/**
 * Update a function
 */
export async function updateFunction(
  functionId: string,
  update: FunctionUpdate
): Promise<ApiResponse<Function>> {
  return fetchFunctionsApi<Function>(`/functions/${functionId}`, {
    method: "PUT",
    body: JSON.stringify(update),
  });
}

/**
 * Delete a function
 */
export async function deleteFunction(
  functionId: string
): Promise<ApiResponse<{ success: boolean; message: string }>> {
  return fetchFunctionsApi<{ success: boolean; message: string }>(
    `/functions/${functionId}`,
    { method: "DELETE" }
  );
}

// ============================================================================
// Function Invocation
// ============================================================================

/**
 * Invoke a function
 */
export async function invokeFunction(
  functionId: string,
  request: FunctionInvokeRequest
): Promise<ApiResponse<FunctionInvokeResponse>> {
  return fetchFunctionsApi<FunctionInvokeResponse>(
    `/functions/${functionId}/invoke`,
    {
      method: "POST",
      body: JSON.stringify(request),
    }
  );
}

/**
 * Test a function (no execution logging)
 */
export async function testFunction(
  functionId: string,
  request: FunctionInvokeRequest
): Promise<ApiResponse<FunctionInvokeResponse>> {
  return fetchFunctionsApi<FunctionInvokeResponse>(
    `/functions/${functionId}/test`,
    {
      method: "POST",
      body: JSON.stringify(request),
    }
  );
}

// ============================================================================
// Code Validation
// ============================================================================

/**
 * Validate function code without saving
 */
export async function validateFunctionCode(
  code: string
): Promise<ApiResponse<FunctionValidateResponse>> {
  const request: FunctionValidateRequest = { code };
  return fetchFunctionsApi<FunctionValidateResponse>("/functions/validate", {
    method: "POST",
    body: JSON.stringify(request),
  });
}

// ============================================================================
// Version History
// ============================================================================

/**
 * Get version history for a function
 */
export async function getFunctionVersions(
  functionId: string,
  limit?: number
): Promise<ApiResponse<FunctionVersion[]>> {
  const params = limit ? `?limit=${limit}` : "";
  return fetchFunctionsApi<FunctionVersion[]>(
    `/functions/${functionId}/versions${params}`
  );
}

/**
 * Restore a function to a specific version
 */
export async function restoreFunctionVersion(
  functionId: string,
  version: number,
  reason?: string
): Promise<ApiResponse<Function>> {
  const params = reason ? `?reason=${encodeURIComponent(reason)}` : "";
  return fetchFunctionsApi<Function>(
    `/functions/${functionId}/versions/${version}/restore${params}`,
    { method: "POST" }
  );
}

// ============================================================================
// Execution History
// ============================================================================

/**
 * Get execution history for a function
 */
export async function getFunctionExecutions(
  functionId: string,
  limit?: number,
  offset?: number
): Promise<ApiResponse<FunctionExecution[]>> {
  const params = new URLSearchParams();
  if (limit) params.set("limit", String(limit));
  if (offset) params.set("offset", String(offset));
  const query = params.toString();
  return fetchFunctionsApi<FunctionExecution[]>(
    `/functions/${functionId}/executions${query ? `?${query}` : ""}`
  );
}

// ============================================================================
// Health Check
// ============================================================================

/**
 * Check Functions module health
 */
export async function getFunctionsHealth(): Promise<
  ApiResponse<{ status: string; database: string; feature_enabled: boolean }>
> {
  return fetchFunctionsApi<{
    status: string;
    database: string;
    feature_enabled: boolean;
  }>("/functions/health");
}

// ============================================================================
// Playground
// ============================================================================

/**
 * Parse playground code to extract function name and parameters
 */
export async function parsePlaygroundCode(
  code: string
): Promise<ApiResponse<PlaygroundParseResponse>> {
  const request: PlaygroundParseRequest = { code };
  return fetchFunctionsApi<PlaygroundParseResponse>(
    "/functions/playground/parse",
    {
      method: "POST",
      body: JSON.stringify(request),
    }
  );
}

/**
 * Execute playground code without saving
 */
export async function executePlaygroundCode(
  code: string,
  parameters: Record<string, unknown> = {}
): Promise<ApiResponse<FunctionInvokeResponse>> {
  const request: PlaygroundExecuteRequest = { code, parameters };
  return fetchFunctionsApi<FunctionInvokeResponse>(
    "/functions/playground/execute",
    {
      method: "POST",
      body: JSON.stringify(request),
    }
  );
}
