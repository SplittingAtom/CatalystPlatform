/**
 * API client for database status and backup/restore endpoints.
 */

import type {
  DatabaseStatusResponse,
  BackupListResponse,
  BackupCreateResponse,
  RestoreResponse,
} from "@/types/databases";
import { getAuthToken } from "./client";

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

/**
 * List available backups for a database.
 */
export async function listBackups(dbId: string): Promise<ApiResponse<BackupListResponse>> {
  return fetchApi<BackupListResponse>(`/databases/${dbId}/backups`);
}

/**
 * Create a backup of a database.
 */
export async function createBackup(dbId: string): Promise<ApiResponse<BackupCreateResponse>> {
  return fetchApi<BackupCreateResponse>(`/databases/${dbId}/backup`, {
    method: "POST",
  });
}

/**
 * Restore a database from a backup file.
 */
export async function restoreBackup(
  dbId: string,
  filename: string
): Promise<ApiResponse<RestoreResponse>> {
  return fetchApi<RestoreResponse>(`/databases/${dbId}/restore`, {
    method: "POST",
    body: JSON.stringify({ filename }),
  });
}

/**
 * Delete a backup file.
 */
export async function deleteBackup(
  dbId: string,
  filename: string
): Promise<ApiResponse<{ success: boolean; message: string }>> {
  return fetchApi<{ success: boolean; message: string }>(
    `/databases/${dbId}/backups/${encodeURIComponent(filename)}`,
    { method: "DELETE" }
  );
}
