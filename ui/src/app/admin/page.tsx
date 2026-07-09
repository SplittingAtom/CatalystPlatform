"use client";

import { useState, useEffect, useMemo } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Server, Settings, Shield, ShieldAlert, Sliders } from "lucide-react";
import { CatalystLogo } from "@/components/catalyst-logo";
import { Card, CardContent } from "@/components/ui/card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { ThemeToggle } from "@/components/theme-toggle";
import { ErrorBoundary } from "@/components/error-boundary";
import { ConfigurationsPanel, InfrastructurePanel } from "@/components/admin";
import { getHealth } from "@/lib/api";
import { useAuth } from "@/components/auth/auth-provider";
import { isAdminSection, type AdminSection } from "@/lib/admin-window";
import { INTERVALS } from "@/lib/constants";
import { AppInitSkeleton } from "@/components/ui/loading-skeletons";

/**
 * Unified Systems Admin UI combining the Configurations and Infrastructure
 * sections. Opened in its own browser window from the main app (see
 * lib/admin-window.ts); auth session and theme are shared via localStorage.
 */
export default function SystemsAdminPage() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { user, isLoading, authEnabled, canRead } = useAuth();
  const [apiStatus, setApiStatus] = useState<"checking" | "online" | "offline">("checking");

  const canConfigurations = canRead("configurations");
  const canInfrastructure = !authEnabled || !!user?.is_super_admin;

  const accessibleSections = useMemo(() => {
    const sections: AdminSection[] = [];
    if (canConfigurations) sections.push("configurations");
    if (canInfrastructure) sections.push("infrastructure");
    return sections;
  }, [canConfigurations, canInfrastructure]);

  const requestedSection = searchParams.get("section");
  const [section, setSection] = useState<AdminSection>(
    isAdminSection(requestedSection) ? requestedSection : "configurations"
  );

  // Redirect to login if auth is enabled and user is not logged in
  useEffect(() => {
    if (!isLoading && authEnabled && !user) {
      router.push("/login");
    }
  }, [isLoading, authEnabled, user, router]);

  // Once permissions are known, make sure the active section is accessible
  useEffect(() => {
    if (isLoading || accessibleSections.length === 0) return;
    if (!accessibleSections.includes(section)) {
      setSection(accessibleSections[0]);
    }
  }, [isLoading, accessibleSections, section]);

  const handleSectionChange = (value: string) => {
    if (!isAdminSection(value)) return;
    setSection(value);
    router.replace(`/admin?section=${value}`, { scroll: false });
  };

  useEffect(() => {
    const checkHealth = async () => {
      const result = await getHealth();
      setApiStatus(result.data?.status === "healthy" ? "online" : "offline");
    };
    checkHealth();
    const interval = setInterval(checkHealth, INTERVALS.HEALTH_CHECK);
    return () => clearInterval(interval);
  }, []);

  // Show loading while checking auth
  if (isLoading) {
    return <AppInitSkeleton />;
  }

  // Don't render if auth is required and user is not logged in
  if (authEnabled && !user) {
    return null;
  }

  return (
    <Tabs
      value={section}
      onValueChange={handleSectionChange}
      className="h-screen flex flex-col bg-background"
    >
      {/* Auth Disabled Banner */}
      {!authEnabled && (
        <Alert className="rounded-none border-x-0 border-t-0 bg-yellow-500/10 border-yellow-500/50">
          <ShieldAlert className="h-4 w-4 text-yellow-600" />
          <AlertDescription className="text-yellow-700 dark:text-yellow-400">
            Authentication is disabled. Systems administration is available to all users.
          </AlertDescription>
        </Alert>
      )}

      {/* Header */}
      <header className="border-b flex-shrink-0">
        <div className="px-4 py-2 flex items-center justify-between gap-4 overflow-x-auto">
          <div className="flex items-center gap-4 min-w-0">
            <div className="flex items-center gap-2 px-2 py-1">
              <CatalystLogo className="h-6 w-6 text-primary" />
              <h1 className="text-xl font-semibold whitespace-nowrap">
                Catalyst <span className="text-muted-foreground">Systems Admin</span>
              </h1>
            </div>
            {accessibleSections.length > 0 && (
              <TabsList>
                {canConfigurations && (
                  <TabsTrigger value="configurations" className="flex items-center gap-2">
                    <Sliders className="h-4 w-4" />
                    <span className="hidden sm:inline">Configurations</span>
                  </TabsTrigger>
                )}
                {canInfrastructure && (
                  <TabsTrigger value="infrastructure" className="flex items-center gap-2">
                    <Server className="h-4 w-4" />
                    <span className="hidden sm:inline">Infrastructure</span>
                  </TabsTrigger>
                )}
              </TabsList>
            )}
          </div>
          <div className="flex items-center gap-2">
            <div className="bg-muted inline-flex h-9 items-center justify-center rounded-lg px-3 gap-2 text-sm">
              <span
                className={`h-2 w-2 rounded-full ${
                  apiStatus === "online"
                    ? "bg-green-500"
                    : apiStatus === "offline"
                    ? "bg-red-500"
                    : "bg-yellow-500 animate-pulse"
                }`}
              />
              <span className="text-muted-foreground font-medium whitespace-nowrap">
                {apiStatus === "checking" ? "Checking..." : apiStatus === "online" ? "API Online" : "API Offline"}
              </span>
            </div>
            <div className="bg-muted inline-flex h-9 items-center justify-center rounded-lg p-[3px]">
              <ThemeToggle />
            </div>
          </div>
        </div>
      </header>

      {/* Main Content */}
      <main className="flex-1 overflow-auto p-6">
        <div className="max-w-7xl mx-auto">
          {accessibleSections.length === 0 ? (
            <Card>
              <CardContent className="py-12 text-center space-y-4">
                <Shield className="h-16 w-16 mx-auto text-muted-foreground" />
                <h2 className="text-xl font-semibold">Access Denied</h2>
                <p className="text-muted-foreground max-w-md mx-auto">
                  You need configurations access or super admin privileges to use
                  the Systems Admin UI.
                </p>
              </CardContent>
            </Card>
          ) : (
            <>
              {canConfigurations && (
                <TabsContent value="configurations" className="mt-0">
                  <ErrorBoundary name="Configurations">
                    <div className="flex items-center gap-3 mb-6">
                      <Settings className="h-8 w-8 text-primary" />
                      <div>
                        <h2 className="text-2xl font-bold">System Configurations</h2>
                        <p className="text-muted-foreground">
                          Manage platform settings and integrations
                        </p>
                      </div>
                    </div>
                    <ConfigurationsPanel />
                  </ErrorBoundary>
                </TabsContent>
              )}
              {canInfrastructure && (
                <TabsContent value="infrastructure" className="mt-0">
                  <ErrorBoundary name="Infrastructure">
                    <InfrastructurePanel />
                  </ErrorBoundary>
                </TabsContent>
              )}
            </>
          )}
        </div>
      </main>
    </Tabs>
  );
}
