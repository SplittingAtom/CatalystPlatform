/**
 * Shared API client infrastructure.
 *
 * Provides the base fetch wrapper, auth token management, and request
 * deduplication used by all API modules.
 */

export const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
export const RUST_API_BASE = process.env.NEXT_PUBLIC_RUST_API_URL || "http://localhost:8817";

// Global auth token - set by AuthProvider when session changes
let globalAuthToken: string | null = null;

// Callback to attempt token refresh on 401 - set by AuthProvider
let tokenRefreshFn: (() => Promise<string | null>) | null = null;

// Guard to prevent concurrent refresh attempts
let refreshInProgress: Promise<string | null> | null = null;

/**
 * Set the global auth token for API requests.
 * Called by AuthProvider when the session changes.
 *
 * Also mirrors the token into a domain-wide cookie so sibling apps
 * (Workspaces portal, git-admin forward-auth) share the Catalyst session
 * (SSO via the shared .atom.splittingatom.io cookie domain — identity ADR).
 */
export function setAuthToken(token: string | null) {
  globalAuthToken = token;
  syncSessionCookie(token);
}

const SESSION_COOKIE = "catalyst_token";
const DEFAULT_TOKEN_TTL_SECONDS = 3600; // GOTRUE_JWT_EXP fallback

function cookieTtlSeconds(token: string): number {
  try {
    const payload = JSON.parse(
      atob(token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/")),
    );
    if (typeof payload.exp === "number") {
      const remaining = Math.floor(payload.exp - Date.now() / 1000);
      if (remaining > 0) return remaining;
    }
  } catch {
    /* not a JWT — fall through to the default */
  }
  return DEFAULT_TOKEN_TTL_SECONDS;
}

function syncSessionCookie(token: string | null) {
  if (typeof document === "undefined") return;
  const host = window.location.hostname;
  const parts = host.split(".");
  // app.example.com -> .example.com; bare hosts (localhost, IPs) get no Domain
  const domain = parts.length > 2 && !/^\d+\.\d+\.\d+\.\d+$/.test(host)
    ? `; Domain=.${parts.slice(-3).join(".")}`
    : "";
  const secure = window.location.protocol === "https:" ? "; Secure" : "";
  if (token) {
    // Max-Age tracks the JWT's own exp: the cookie must not outlive the
    // token inside it, or sibling apps read a stale token and think they're
    // authenticated while every request 401s.
    document.cookie =
      `${SESSION_COOKIE}=${token}; Path=/${domain}${secure}; SameSite=Lax; Max-Age=${cookieTtlSeconds(token)}`;
  } else {
    document.cookie = `${SESSION_COOKIE}=; Path=/${domain}; Max-Age=0`;
  }
}

/**
 * Get the current auth token.
 */
export function getAuthToken(): string | null {
  return globalAuthToken;
}

/**
 * Register a callback that attempts to refresh the auth token.
 * Called by AuthProvider on mount. Returns the new token or null.
 */
export function setTokenRefreshFn(fn: (() => Promise<string | null>) | null) {
  tokenRefreshFn = fn;
}

/**
 * Attempt to refresh the auth token (deduplicated).
 * Returns the new token or null if refresh failed.
 */
async function attemptTokenRefresh(): Promise<string | null> {
  if (!tokenRefreshFn) return null;

  // Deduplicate: if a refresh is already in progress, wait for it
  if (refreshInProgress) return refreshInProgress;

  refreshInProgress = tokenRefreshFn().finally(() => {
    refreshInProgress = null;
  });

  return refreshInProgress;
}

export interface ApiResponse<T> {
  data?: T;
  error?: string;
}

// ============================================================================
// Request Deduplication
// ============================================================================

// Cache for in-flight requests to deduplicate concurrent calls
const pendingRequests = new Map<string, Promise<ApiResponse<unknown>>>();

/**
 * Deduplicate concurrent requests with the same cache key.
 * Multiple calls with the same key will share the same in-flight promise.
 */
export function deduplicatedFetch<T>(
  cacheKey: string,
  fetchFn: () => Promise<ApiResponse<T>>
): Promise<ApiResponse<T>> {
  const existing = pendingRequests.get(cacheKey);
  if (existing) {
    return existing as Promise<ApiResponse<T>>;
  }

  const promise = fetchFn().finally(() => {
    pendingRequests.delete(cacheKey);
  });

  pendingRequests.set(cacheKey, promise as Promise<ApiResponse<unknown>>);
  return promise;
}

/**
 * Base fetch wrapper with auth token injection, 401 retry, and error handling.
 */
export async function fetchApi<T>(
  endpoint: string,
  options?: RequestInit
): Promise<ApiResponse<T>> {
  const doFetch = async (token: string | null): Promise<Response> => {
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
    };

    if (token && !options?.headers?.hasOwnProperty("Authorization")) {
      headers["Authorization"] = `Bearer ${token}`;
    }

    return fetch(`${API_BASE}${endpoint}`, {
      ...options,
      headers: {
        ...headers,
        ...options?.headers,
      },
    });
  };

  try {
    let response = await doFetch(globalAuthToken);

    // On 401, attempt a single token refresh and retry
    if (response.status === 401 && globalAuthToken) {
      const newToken = await attemptTokenRefresh();
      if (newToken) {
        response = await doFetch(newToken);
      }
    }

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
 * Fetch wrapper for the Rust data plane.
 */
export async function fetchRustApi<T>(
  endpoint: string,
  options?: RequestInit
): Promise<ApiResponse<T>> {
  try {
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
    };

    if (globalAuthToken) {
      headers["Authorization"] = `Bearer ${globalAuthToken}`;
    }

    const response = await fetch(`${RUST_API_BASE}${endpoint}`, {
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
