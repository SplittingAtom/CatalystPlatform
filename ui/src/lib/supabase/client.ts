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

// One-shot SSO link confirmation for the next password login (CAT-301). The
// link token itself never touches JS: it is an HttpOnly cookie on the API host,
// sent because the login fetch uses credentials: "include".
let pendingSsoLinkConfirm = false;

/** Whether the next password login confirms linking the pending Microsoft account. */
export function setPendingSsoLinkConfirm(confirm: boolean) {
  pendingSsoLinkConfirm = confirm;
}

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

      if (grantType === "password") {
        // Login request - proxy through /auth/login
        const body = init?.body ? JSON.parse(init.body as string) : {};
        const linkConfirm = pendingSsoLinkConfirm;
        pendingSsoLinkConfirm = false; // single use, whatever the outcome

        return fetch(`${API_URL}/auth/login`, {
          method: "POST",
          // Sends the API-host SSO link cookie (if any); the API consumes it.
          credentials: "include",
          headers: {
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            email: body.email,
            password: body.password,
            ...(linkConfirm ? { sso_link_confirm: true } : {}),
          }),
        });
      } else if (grantType === "refresh_token") {
        // Refresh request - proxy through /auth/refresh
        const body = init?.body ? JSON.parse(init.body as string) : {};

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
      // Forward only the bearer token. supabase-js also sends apikey and
      // x-client-info, which the API's CORS policy does not allow, so the
      // preflight failed and setSession() (used by the SSO completion page)
      // could never validate the session.
      const authorization = new Headers(init?.headers).get("Authorization");
      return fetch(`${API_URL}/auth/user`, {
        method: "GET",
        headers: authorization ? { Authorization: authorization } : {},
      });
    }

    // For other requests, use the original fetch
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

  if (!supabaseUrl || !supabaseAnonKey) {
    return null;
  }

  if (!supabaseClient) {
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
