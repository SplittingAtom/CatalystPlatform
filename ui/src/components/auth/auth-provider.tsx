"use client";

import {
  createContext,
  useContext,
  useEffect,
  useState,
  useCallback,
  type ReactNode,
} from "react";
import type { Session, AuthChangeEvent } from "@supabase/supabase-js";
import { getSupabaseClient } from "@/lib/supabase/client";
import { getAuthStatus, getCurrentUser, syncUser, logout as apiLogout, setAuthToken, setTokenRefreshFn } from "@/lib/api";
import type {
  AuthContextType,
  CurrentUser,
  PermissionMatrix,
  Module,
  AccessLevel,
} from "@/types/auth";
import { ANONYMOUS_USER, hasAccess, canRead, canWrite } from "@/types/auth";

const AuthContext = createContext<AuthContextType | null>(null);

interface AuthProviderProps {
  children: ReactNode;
}

export function AuthProvider({ children }: AuthProviderProps) {
  const [user, setUser] = useState<CurrentUser | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [authEnabled, setAuthEnabled] = useState(false);
  const [supabaseUrl, setSupabaseUrl] = useState<string | null>(null);
  const [session, setSession] = useState<Session | null>(null);

  // Check auth status on mount
  useEffect(() => {
    const checkAuthStatus = async () => {
      try {
        const result = await getAuthStatus();
        if (result.data) {
          setAuthEnabled(result.data.enabled);
          setSupabaseUrl(result.data.supabase_url || null);

          if (!result.data.enabled) {
            // Auth disabled - use anonymous user with full access
            setUser(ANONYMOUS_USER);
            setIsLoading(false);
            return;
          }
        }
      } catch (error) {
        console.error("Failed to check auth status:", error);
        // Assume auth is disabled on error
        setUser(ANONYMOUS_USER);
        setIsLoading(false);
        return;
      }

      // Auth is enabled - check for existing session
      const supabase = getSupabaseClient();
      if (!supabase) {
        console.error("Supabase client not available");
        setIsLoading(false);
        return;
      }

      // Register token refresh callback for automatic 401 retry
      setTokenRefreshFn(async () => {
        const { data: { session: refreshed } } = await supabase.auth.refreshSession();
        if (refreshed) {
          setSession(refreshed);
          setAuthToken(refreshed.access_token);
          return refreshed.access_token;
        }
        return null;
      });

      // Get initial session and refresh if expired
      const { data: { session: initialSession } } = await supabase.auth.getSession();
      if (initialSession) {
        const isExpired = initialSession.expires_at
          ? initialSession.expires_at * 1000 <= Date.now()
          : false;

        if (isExpired) {
          // Token expired - refresh before using it
          const { data: { session: refreshedSession }, error: refreshError } =
            await supabase.auth.refreshSession();
          if (refreshedSession) {
            setSession(refreshedSession);
            setAuthToken(refreshedSession.access_token);
            await fetchUserFromApi(refreshedSession.access_token);
          } else {
            // Refresh failed - clear stale session, user must re-login
            console.warn("[Auth] Session expired and refresh failed:", refreshError?.message);
            setUser(null);
            setAuthToken(null);
          }
        } else {
          setSession(initialSession);
          setAuthToken(initialSession.access_token);
          await fetchUserFromApi(initialSession.access_token);
        }
      }
      setIsLoading(false);

      // Listen for auth changes
      const { data: { subscription } } = supabase.auth.onAuthStateChange(
        async (event: AuthChangeEvent, newSession: Session | null) => {
          setSession(newSession);
          setAuthToken(newSession?.access_token || null);

          if (event === "SIGNED_IN" && newSession) {
            await fetchUserFromApi(newSession.access_token);
          } else if (event === "SIGNED_OUT") {
            setUser(null);
          } else if (event === "TOKEN_REFRESHED" && newSession) {
            await fetchUserFromApi(newSession.access_token);
          }
        }
      );

      return () => {
        subscription.unsubscribe();
        setTokenRefreshFn(null);
      };
    };

    checkAuthStatus();
  }, []);

  const fetchUserFromApi = async (token: string) => {
    try {
      // Sync user to ensure they exist in our database
      await syncUser(token);

      // Fetch user details
      const result = await getCurrentUser(token);
      if (result.data) {
        setUser(result.data);
      }
    } catch (error) {
      console.error("Failed to fetch user:", error);
    }
  };

  const login = useCallback(
    async (email: string, password: string): Promise<{ error?: string }> => {
      const supabase = getSupabaseClient();
      if (!supabase) {
        console.error("[Auth] Supabase client not available");
        return { error: "Authentication not configured. Check browser console for details." };
      }

      try {
        const { data, error } = await supabase.auth.signInWithPassword({
          email,
          password,
        });

        if (error) {
          console.error("[Auth] Sign in error:", error);
          return { error: error.message };
        }

        if (data.session) {
          setSession(data.session);
          setAuthToken(data.session.access_token);
          await fetchUserFromApi(data.session.access_token);
        }

        return {};
      } catch (err) {
        console.error("[Auth] Unexpected error during login:", err);
        return { error: `Login failed: ${err instanceof Error ? err.message : "Unknown error"}` };
      }
    },
    []
  );

  const logout = useCallback(async () => {
    const supabase = getSupabaseClient();

    // Log logout on backend
    if (session?.access_token) {
      try {
        await apiLogout(session.access_token);
      } catch (error) {
        console.error("Failed to log logout:", error);
      }
    }

    // Terminate the Foundry BFF session too — it holds an httpOnly cookie on
    // the foundry host that can otherwise keep minting platform tokens after
    // this sign-out. no-cors: the response is opaque, but the browser still
    // applies its cookie clears; the httpOnly session cookie is same-site so
    // it rides along without CORS setup on the BFF.
    try {
      const host = window.location.hostname;
      if (host.endsWith("atom.splittingatom.io")) {
        await fetch("https://foundry.atom.splittingatom.io/bff/auth/logout", {
          method: "POST",
          mode: "no-cors",
          credentials: "include",
        });
      }
    } catch (error) {
      console.error("Failed to end Foundry session:", error);
    }

    // Sign out from Supabase
    if (supabase) {
      await supabase.auth.signOut();
    }

    setUser(null);
    setSession(null);
    setAuthToken(null);
  }, [session]);

  const hasAccessFn = useCallback(
    (module: Module, level: AccessLevel = "reader"): boolean => {
      if (!authEnabled) return true;
      if (!user) return false;
      return hasAccess(user.effective_permissions, module, level);
    },
    [authEnabled, user]
  );

  const canReadFn = useCallback(
    (module: Module): boolean => {
      if (!authEnabled) return true;
      if (!user) return false;
      return canRead(user.effective_permissions, module);
    },
    [authEnabled, user]
  );

  const canWriteFn = useCallback(
    (module: Module): boolean => {
      if (!authEnabled) return true;
      if (!user) return false;
      return canWrite(user.effective_permissions, module);
    },
    [authEnabled, user]
  );

  const contextValue: AuthContextType = {
    user,
    isLoading,
    authEnabled,
    supabaseUrl,
    permissions: user?.effective_permissions || null,
    login,
    logout,
    hasAccess: hasAccessFn,
    canRead: canReadFn,
    canWrite: canWriteFn,
  };

  return (
    <AuthContext.Provider value={contextValue}>{children}</AuthContext.Provider>
  );
}

export function useAuth(): AuthContextType {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error("useAuth must be used within an AuthProvider");
  }
  return context;
}
