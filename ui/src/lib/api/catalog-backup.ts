/**
 * API client for catalog backup and restore operations
 */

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
    if (token) {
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

    try {
      const data = await response.json();
      return { data };
    } catch {
      return { error: "Invalid response from server" };
    }
  } catch (error) {
    return { error: String(error) };
  }
}

// Types

export interface CatalogBackupInfo {
  filename: string;
  created_at: string;
  size_bytes: number;
  size_formatted: string;
  includes_credentials: boolean;
  bucket_count: number;
  override_count: number;
}

export interface BackupCreateRequest {
  password: string;
}

export interface BackupCreateResponse {
  success: boolean;
  message: string;
  filename: string;
  size_bytes: number;
  size_formatted: string;
  bucket_count: number;
  override_count: number;
}

export interface BackupListResponse {
  backups: CatalogBackupInfo[];
  total: number;
}

export interface RestoreRequest {
  filename: string;
  password: string;
  restore_buckets?: boolean;
  restore_overrides?: boolean;
}

export interface RestoreResponse {
  success: boolean;
  message: string;
  buckets_restored: number;
  buckets_updated: number;
  buckets_skipped: number;
  overrides_restored: number;
  warnings: string[];
}

export interface BackupDeleteResponse {
  success: boolean;
  message: string;
}

// API Functions

/**
 * Create a new password-protected catalog backup
 */
export async function createCatalogBackup(
  password: string
): Promise<ApiResponse<BackupCreateResponse>> {
  return fetchApi<BackupCreateResponse>("/config/catalog-backup/", {
    method: "POST",
    body: JSON.stringify({ password }),
  });
}

/**
 * List all available catalog backups
 */
export async function listCatalogBackups(): Promise<
  ApiResponse<BackupListResponse>
> {
  return fetchApi<BackupListResponse>("/config/catalog-backup/");
}

/**
 * Get detailed info about a backup (requires password to decrypt)
 */
export async function getCatalogBackupInfo(
  filename: string,
  password: string
): Promise<ApiResponse<CatalogBackupInfo>> {
  return fetchApi<CatalogBackupInfo>(
    `/config/catalog-backup/${encodeURIComponent(filename)}/info`,
    {
      method: "POST",
      body: JSON.stringify({ password }),
    }
  );
}

/**
 * Download a backup file
 */
export async function downloadCatalogBackup(filename: string): Promise<void> {
  const token = getAuthToken();
  const headers: Record<string, string> = {};
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }

  const response = await fetch(
    `${API_BASE}/config/catalog-backup/${encodeURIComponent(filename)}`,
    { headers }
  );

  if (!response.ok) {
    throw new Error(`Download failed: ${response.status}`);
  }

  const blob = await response.blob();
  const url = window.URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  window.URL.revokeObjectURL(url);
  document.body.removeChild(a);
}

/**
 * Restore catalog configuration from a backup
 */
export async function restoreCatalogBackup(
  request: RestoreRequest
): Promise<ApiResponse<RestoreResponse>> {
  return fetchApi<RestoreResponse>("/config/catalog-backup/restore", {
    method: "POST",
    body: JSON.stringify(request),
  });
}

/**
 * Delete a backup file
 */
export async function deleteCatalogBackup(
  filename: string
): Promise<ApiResponse<BackupDeleteResponse>> {
  return fetchApi<BackupDeleteResponse>(
    `/config/catalog-backup/${encodeURIComponent(filename)}`,
    { method: "DELETE" }
  );
}
