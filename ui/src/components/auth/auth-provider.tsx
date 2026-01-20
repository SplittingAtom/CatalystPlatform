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
import { getAuthStatus, getCurrentUser, syncUser, logout as apiLogout, setAuthToken } from "@/lib/api";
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

      // Get initial session
      const { data: { session: initialSession } } = await supabase.auth.getSession();
      if (initialSession) {
        setSession(initialSession);
        setAuthToken(initialSession.access_token);
        await fetchUserFromApi(initialSession.access_token);
      }
      setIsLoading(false);

      // Listen for auth changes
      const { data: { subscription } } = supabase.auth.onAuthStateChange(
        async (event: AuthChangeEvent, newSession: Session | null) => {
          console.log("Auth state changed:", event);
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
      console.log("[Auth] Login attempt for:", email);
      const supabase = getSupabaseClient();
      if (!supabase) {
        console.error("[Auth] Supabase client not available");
        return { error: "Authentication not configured. Check browser console for details." };
      }

      console.log("[Auth] Calling signInWithPassword...");
      try {
        const { data, error } = await supabase.auth.signInWithPassword({
          email,
          password,
        });

        console.log("[Auth] Sign in result:", { hasData: !!data, hasError: !!error });

        if (error) {
          console.error("[Auth] Sign in error:", error);
          return { error: error.message };
        }

        if (data.session) {
          console.log("[Auth] Session received, syncing user...");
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
