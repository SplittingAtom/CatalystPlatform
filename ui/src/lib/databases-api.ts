/**
 * API client for database status endpoints.
 */

import type { DatabaseStatusResponse } from "@/types/databases";
import { getAuthToken } from "./api";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

interface ApiResponse<T> {
  data?: T;
  error?: string;
}

async function fetchApi<T>(
  endpoint: string,
  options?: RequestInit
): Promise<ApiResponse<T>> {
  try {
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
    };

    const token = getAuthToken();
    if (token && !options?.headers?.hasOwnProperty("Authorization")) {
      headers["Authorization"] = `Bearer ${token}`;
    }

    const response = await fetch(`${API_BASE}${endpoint}`, {
      ...options,
      headers: {
        ...headers,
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

/**
 * Get status and health metrics for all platform databases.
 */
export async function getDatabaseStatus(): Promise<ApiResponse<DatabaseStatusResponse>> {
  return fetchApi<DatabaseStatusResponse>("/databases/status");
}
