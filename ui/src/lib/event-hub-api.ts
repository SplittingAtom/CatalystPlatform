/**
 * API client for Event Hub module
 */

import { getAuthToken } from "./api";
import type { EventHubHealth, StreamInfo } from "@/types/events";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export interface ApiResponse<T> {
  data?: T;
  error?: string;
}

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

async function fetchEventHubApi<T>(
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

export async function getEventHubHealth(): Promise<ApiResponse<EventHubHealth>> {
  return fetchEventHubApi<EventHubHealth>("/event-hub/health");
}

export async function getEventHubStreams(): Promise<ApiResponse<{ streams: Record<string, StreamInfo> }>> {
  return fetchEventHubApi<{ streams: Record<string, StreamInfo> }>("/event-hub/streams");
}

export function getEventHubSseUrl(filters: { streams: string[]; eventTypes?: string[] }): string {
  const params = new URLSearchParams();
  params.set("streams", filters.streams.join(","));
  if (filters.eventTypes?.length) {
    params.set("event_types", filters.eventTypes.join(","));
  }
  const token = getAuthToken();
  if (token) {
    params.set("token", token);
  }
  return `${API_BASE}/event-hub/sse?${params.toString()}`;
}
