import type { ApiResponse } from "@/lib/api";
import { getAuthToken } from "@/lib/api";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export type TerminalFile = "dockerfile" | "entrypoint" | "bashrc";

export interface TerminalFiles {
  dockerfile: string;
  entrypoint: string;
  bashrc: string;
}

export interface BuildStatus {
  build_id: string;
  status: "building" | "success" | "failed";
  logs: string;
  started_at: number;
  completed_at: number | null;
  duration_seconds: number | null;
}

function authHeaders(): Record<string, string> {
  const token = getAuthToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  return headers;
}

export async function getTerminalFiles(): Promise<ApiResponse<TerminalFiles>> {
  try {
    const response = await fetch(`${API_BASE}/terminal/config/files`, {
      headers: authHeaders(),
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

export async function updateTerminalFile(
  file: TerminalFile,
  content: string
): Promise<ApiResponse<{ success: boolean; file: string; size: number }>> {
  try {
    const response = await fetch(`${API_BASE}/terminal/config/files`, {
      method: "PUT",
      headers: authHeaders(),
      body: JSON.stringify({ file, content }),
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

export async function triggerRebuild(): Promise<
  ApiResponse<{ build_id: string; status: string }>
> {
  try {
    const response = await fetch(`${API_BASE}/terminal/rebuild`, {
      method: "POST",
      headers: authHeaders(),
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

export async function getBuildStatus(
  buildId: string
): Promise<ApiResponse<BuildStatus>> {
  try {
    const response = await fetch(
      `${API_BASE}/terminal/rebuild/${encodeURIComponent(buildId)}`,
      { headers: authHeaders() }
    );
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
