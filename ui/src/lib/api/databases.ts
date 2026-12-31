/**
 * API client for database status and backup endpoints.
 */

import type {
  DatabaseStatusResponse,
  BackupRun,
  BackupStatusResponse,
} from "@/types/databases";
import { getAuthToken } from "./client";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

interface ApiResponse<T> {
  data?: T;
  error?: string;
}

/** The API's own message, not the JSON around it. */
function errorMessage(text: string): string {
  try {
    const detail = JSON.parse(text)?.detail;
    return typeof detail === "string" ? detail : text;
  } catch {
    return text;
  }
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
      const text = await response.text();
      return { error: errorMessage(text) || `HTTP ${response.status}` };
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
 * Get the backup schedule and its recent runs. A run covers all platform databases.
 */
export async function getBackupStatus(): Promise<ApiResponse<BackupStatusResponse>> {
  return fetchApi<BackupStatusResponse>("/databases/backups");
}

/**
 * Start a backup of all platform databases now.
 */
export async function startBackup(): Promise<ApiResponse<BackupRun>> {
  return fetchApi<BackupRun>("/databases/backups", { method: "POST" });
}
