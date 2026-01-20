/**
 * Supabase client for browser-side authentication
 *
 * Note: We proxy auth requests through the Catalyst API server to avoid
 * CORS issues with direct GoTrue access. The API endpoints are:
 * - POST /auth/login - Login with email/password
 * - POST /auth/refresh - Refresh access token
 * - GET /auth/user - Get user info from token
 */

import { createBrowserClient } from "@supabase/ssr";
import type { SupabaseClient } from "@supabase/supabase-js";

let supabaseClient: SupabaseClient | null = null;

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

/**
 * Custom fetch that proxies auth requests through the Catalyst API.
 * This avoids CORS issues when GoTrue is accessed directly.
 */
function createProxyFetch() {
  return async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const url = typeof input === "string" ? input : input.toString();

    // Proxy token requests through our API
    if (url.includes("/auth/v1/token")) {
      const urlObj = new URL(url);
      const grantType = urlObj.searchParams.get("grant_type");

      console.log("[Supabase] Proxying auth request, grant_type:", grantType);

      if (grantType === "password") {
        // Login request - proxy through /auth/login
        const body = init?.body ? JSON.parse(init.body as string) : {};
        console.log("[Supabase] Proxying login for:", body.email);

        return fetch(`${API_URL}/auth/login`, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            email: body.email,
            password: body.password,
          }),
        });
      } else if (grantType === "refresh_token") {
        // Refresh request - proxy through /auth/refresh
        const body = init?.body ? JSON.parse(init.body as string) : {};
        console.log("[Supabase] Proxying token refresh");

        return fetch(`${API_URL}/auth/refresh`, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            refresh_token: body.refresh_token,
          }),
        });
      }
    }

    // Proxy user info requests
    if (url.includes("/auth/v1/user")) {
      console.log("[Supabase] Proxying user info request");
      return fetch(`${API_URL}/auth/user`, {
        method: "GET",
        headers: init?.headers as HeadersInit,
      });
    }

    // For other requests, use the original fetch
    console.log("[Supabase] Direct fetch:", url);
    return fetch(url, init);
  };
}

/**
 * Get or create the Supabase browser client.
 * Returns null if Supabase is not configured.
 */
export function getSupabaseClient(): SupabaseClient | null {
  const supabaseUrl = process.env.NEXT_PUBLIC_SUPABASE_URL;
  const supabaseAnonKey = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY;

  // Debug logging
  if (typeof window !== "undefined") {
    console.log("[Supabase] URL:", supabaseUrl ? "configured" : "MISSING");
    console.log("[Supabase] Anon Key:", supabaseAnonKey ? "configured" : "MISSING");
    console.log("[Supabase] API URL:", API_URL);
  }

  if (!supabaseUrl || !supabaseAnonKey) {
    console.error("[Supabase] Missing configuration:", { supabaseUrl: !!supabaseUrl, supabaseAnonKey: !!supabaseAnonKey });
    return null;
  }

  if (!supabaseClient) {
    console.log("[Supabase] Creating client with API proxy");
    // Use custom fetch to proxy auth requests through the API
    supabaseClient = createBrowserClient(supabaseUrl, supabaseAnonKey, {
      global: {
        fetch: createProxyFetch(),
      },
    });
  }

  return supabaseClient;
}

/**
 * Create a fresh Supabase client instance.
 * Use this when you need a new client (e.g., after logout).
 */
export function createClient(): SupabaseClient | null {
  const supabaseUrl = process.env.NEXT_PUBLIC_SUPABASE_URL;
  const supabaseAnonKey = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY;

  if (!supabaseUrl || !supabaseAnonKey) {
    return null;
  }

  return createBrowserClient(supabaseUrl, supabaseAnonKey, {
    global: {
      fetch: createProxyFetch(),
    },
  });
}

/**
 * Check if Supabase is configured.
 */
export function isSupabaseConfigured(): boolean {
  return !!(
    process.env.NEXT_PUBLIC_SUPABASE_URL &&
    process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY
  );
}
