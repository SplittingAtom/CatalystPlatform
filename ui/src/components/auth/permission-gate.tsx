"use client";

import type { ReactNode } from "react";
import { useAuth } from "./auth-provider";
import type { Module, AccessLevel } from "@/types/auth";

interface PermissionGateProps {
  children: ReactNode;
  module: Module;
  level?: AccessLevel;
  fallback?: ReactNode;
}

/**
 * Conditionally renders children based on user permissions.
 *
 * Usage:
 * ```tsx
 * <PermissionGate module="catalog" level="reader">
 *   <CatalogTab />
 * </PermissionGate>
 * ```
 */
export function PermissionGate({
  children,
  module,
  level = "reader",
  fallback = null,
}: PermissionGateProps) {
  const { hasAccess, isLoading, authEnabled } = useAuth();

  // While loading, show nothing or fallback
  if (isLoading) {
    return fallback;
  }

  // If auth is disabled, always show children
  if (!authEnabled) {
    return <>{children}</>;
  }

  // Check permission
  if (!hasAccess(module, level)) {
    return <>{fallback}</>;
  }

  return <>{children}</>;
}

interface RequireReaderProps {
  children: ReactNode;
  module: Module;
  fallback?: ReactNode;
}

/**
 * Shorthand for PermissionGate with reader level.
 */
export function RequireReader({ children, module, fallback }: RequireReaderProps) {
  return (
    <PermissionGate module={module} level="reader" fallback={fallback}>
      {children}
    </PermissionGate>
  );
}

interface RequireContributorProps {
  children: ReactNode;
  module: Module;
  fallback?: ReactNode;
}

/**
 * Shorthand for PermissionGate with contributor level.
 */
export function RequireContributor({ children, module, fallback }: RequireContributorProps) {
  return (
    <PermissionGate module={module} level="contributor" fallback={fallback}>
      {children}
    </PermissionGate>
  );
}

interface RequireAuthProps {
  children: ReactNode;
  fallback?: ReactNode;
}

/**
 * Requires user to be authenticated (any permission level).
 */
export function RequireAuth({ children, fallback = null }: RequireAuthProps) {
  const { user, isLoading, authEnabled } = useAuth();

  if (isLoading) {
    return <>{fallback}</>;
  }

  if (!authEnabled) {
    return <>{children}</>;
  }

  if (!user) {
    return <>{fallback}</>;
  }

  return <>{children}</>;
}

interface RequireSuperAdminProps {
  children: ReactNode;
  fallback?: ReactNode;
}

/**
 * Requires user to be a super admin.
 */
export function RequireSuperAdmin({ children, fallback = null }: RequireSuperAdminProps) {
  const { user, isLoading, authEnabled } = useAuth();

  if (isLoading) {
    return <>{fallback}</>;
  }

  if (!authEnabled) {
    return <>{children}</>;
  }

  if (!user?.is_super_admin) {
    return <>{fallback}</>;
  }

  return <>{children}</>;
}
