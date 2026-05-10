"use client";

import { useState, useEffect, useMemo, useCallback } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import dynamic from "next/dynamic";
import {
  BarChart3,
  Calendar,
  Code,
  Cpu,
  Database,
  FileText,
  FunctionSquare,
  HardDrive,
  LogOut,
  Network,
  Search,
  Server,
  Settings,
  ShieldAlert,
  Sliders,
  Upload,
  User,
  Users,
} from "lucide-react";
import { LassoIcon } from "@/components/icons/lasso-icon";
import { AppMenu } from "@/components/app-menu";
import { TerminalProvider, TerminalButton, TerminalPanel } from "@/components/terminal";
import { EventHubProvider, NotificationBell, ActivityFeedPanel } from "@/components/event-hub";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ThemeToggle } from "@/components/theme-toggle";
import { ErrorBoundary } from "@/components/error-boundary";
import { HomeTab } from "@/components/home";
import { StorageBreakdownDialog } from "@/components/storage";
import { KeyboardShortcutsDialog } from "@/components/keyboard-shortcuts-dialog";
import { getHealth, getStorageBreakdown, StorageInfo } from "@/lib/api";
import { useAuth } from "@/components/auth/auth-provider";
import { useSchedulerActivity } from "@/hooks/use-scheduler-activity";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Button } from "@/components/ui/button";
import type { Module } from "@/types/auth";
import { AppInitSkeleton, TabSkeleton } from "@/components/ui/loading-skeletons";

const CatalogTab = dynamic(
  () => import("@/components/catalog/catalog-tab").then(m => ({ default: m.CatalogTab })),
  { loading: () => <TabSkeleton type="tree" /> }
);

const IngestionTab = dynamic(
  () => import("@/components/ingestion/ingestion-tab").then(m => ({ default: m.IngestionTab })),
  { loading: () => <TabSkeleton type="cards" /> }
);

const WranglingTab = dynamic(
  () => import("@/components/wrangling/wrangling-tab").then(m => ({ default: m.WranglingTab })),
  { loading: () => <TabSkeleton type="pipeline" /> }
);

const QueryTab = dynamic(
  () => import("@/components/query/query-tab").then(m => ({ default: m.QueryTab })),
  { ssr: false, loading: () => <TabSkeleton type="query" /> }
);

const BiTab = dynamic(
  () => import("@/components/bi/bi-tab").then(m => ({ default: m.BiTab })),
  { ssr: false, loading: () => <TabSkeleton type="cards" /> }
);

const FunctionsTab = dynamic(
  () => import("@/components/functions").then(m => ({ default: m.FunctionsTab })),
  { ssr: false, loading: () => <TabSkeleton type="editor" /> }
);

const WorkspacesTab = dynamic(
  () => import("@/components/workspaces").then(m => ({ default: m.WorkspacesTab })),
  { ssr: false, loading: () => <TabSkeleton type="cards" /> }
);

const LogsTab = dynamic(
  () => import("@/components/logs/logs-tab").then(m => ({ default: m.LogsTab })),
  { loading: () => <TabSkeleton type="log" /> }
);

const SchedulerTab = dynamic(
  () => import("@/components/scheduler/scheduler-tab").then(m => ({ default: m.SchedulerTab })),
  { loading: () => <TabSkeleton type="cards" /> }
);

import { STORAGE_KEYS, INTERVALS, LIMITS } from "@/lib/constants";

const STORAGE_KEY = STORAGE_KEYS.ACTIVE_TAB;
const VALID_TABS = ["home", "catalog", "ingestion", "wrangling", "query", "bi", "functions", "workspaces", "logs", "scheduler"];

// Map of tab names to required modules (home is always accessible)
// Note: "functions" uses "query" permission as it's a developer/data engineer feature
const TAB_MODULES: Record<string, Module | null> = {
  home: null, // Always accessible
  catalog: "catalog",
  ingestion: "ingestion",
  wrangling: "wrangling",
  query: "query",
  bi: "bi",
  functions: "query", // Functions use query permissions
  workspaces: "workspaces",
  logs: "logs",
  scheduler: "scheduler",
};

export default function Home() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { user, isLoading, authEnabled, canRead, logout } = useAuth();
  const [apiStatus, setApiStatus] = useState<"checking" | "online" | "offline">(
    "checking"
  );
  const [activeTab, setActiveTab] = useState<string>("home");
  const [storageInfo, setStorageInfo] = useState<StorageInfo | null>(null);
  const [storageDialogOpen, setStorageDialogOpen] = useState(false);
  const [shortcutsDialogOpen, setShortcutsDialogOpen] = useState(false);
  const [queryInitSql, setQueryInitSql] = useState<string | null>(null);
  const schedulerActive = useSchedulerActivity(canRead("scheduler"));

  const openGistsWindow = () => {
    const width = LIMITS.GISTS_WINDOW_WIDTH;
    const height = LIMITS.GISTS_WINDOW_HEIGHT;
    const left = (window.screen.width - width) / 2;
    const top = (window.screen.height - height) / 2;
    window.open(
      "/gists",
      "gists",
      `width=${width},height=${height},left=${left},top=${top},resizable=yes,scrollbars=yes`
    );
  };

  // Determine which tabs the user can access
  const accessibleTabs = useMemo(() => {
    return VALID_TABS.filter((tab) => {
      const module = TAB_MODULES[tab];
      // Home is always accessible (module is null)
      if (module === null) return true;
      return canRead(module);
    });
  }, [canRead]);

  // Redirect to login if auth is enabled and user is not logged in
  useEffect(() => {
    if (!isLoading && authEnabled && !user) {
      router.push("/login");
    }
  }, [isLoading, authEnabled, user, router]);

  // Load tab from URL query param or localStorage on mount
  useEffect(() => {
    // URL query param takes priority
    const urlTab = searchParams.get("tab");
    if (urlTab && VALID_TABS.includes(urlTab) && accessibleTabs.includes(urlTab)) {
      setActiveTab(urlTab);
      localStorage.setItem(STORAGE_KEY, urlTab);
      return;
    }

    // Fall back to localStorage
    const savedTab = localStorage.getItem(STORAGE_KEY);
    if (savedTab && accessibleTabs.includes(savedTab)) {
      setActiveTab(savedTab);
    } else if (accessibleTabs.length > 0 && !accessibleTabs.includes(activeTab)) {
      // If current tab is not accessible, switch to first accessible tab
      setActiveTab(accessibleTabs[0]);
    }
  }, [accessibleTabs, activeTab, searchParams]);

  // Save tab to localStorage when it changes
  const handleTabChange = (value: string) => {
    setActiveTab(value);
    localStorage.setItem(STORAGE_KEY, value);
  };

  // Navigate from catalog to query tab with pre-filled SQL
  const handleNavigateToQuery = useCallback((sql: string) => {
    setQueryInitSql(sql);
    setActiveTab("query");
    localStorage.setItem(STORAGE_KEY, "query");
  }, []);

  useEffect(() => {
    const checkHealth = async () => {
      const result = await getHealth();
      setApiStatus(result.data?.status === "healthy" ? "online" : "offline");
    };
    checkHealth();
    const interval = setInterval(checkHealth, INTERVALS.HEALTH_CHECK);
    return () => clearInterval(interval);
  }, []);

  // Pull the latest storage totals. Used by the header poller and by the
  // Storage Breakdown dialog after its Refresh button forces a recompute.
  const fetchStorage = useCallback(async () => {
    const result = await getStorageBreakdown();
    if (result.data) {
      setStorageInfo({
        bucket: result.data.multi_bucket_enabled
          ? "All Buckets"
          : result.data.buckets[0]?.bucket || "Unknown",
        total_bytes: result.data.total_bytes,
        object_count: result.data.total_objects,
        size: result.data.total_size,
      });
    }
  }, []);

  useEffect(() => {
    if (isLoading) return;
    fetchStorage();
    const interval = setInterval(fetchStorage, INTERVALS.STORAGE_REFRESH);
    return () => clearInterval(interval);
  }, [isLoading, fetchStorage]);

  // Global keyboard shortcut: ? opens keyboard shortcuts dialog
  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      // Don't trigger when typing in inputs, textareas, or contenteditable
      const target = e.target as HTMLElement;
      if (
        target.tagName === "INPUT" ||
        target.tagName === "TEXTAREA" ||
        target.isContentEditable ||
        target.closest("[role='textbox']")
      ) {
        return;
      }

      if (e.key === "?" && !e.ctrlKey && !e.metaKey && !e.altKey) {
        e.preventDefault();
        setShortcutsDialogOpen(true);
      }
    }

    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, []);

  // Count workload tabs that are accessible
  const workloadTabCount = ["ingestion", "wrangling", "query", "bi", "functions", "workspaces"].filter(
    (tab) => accessibleTabs.includes(tab)
  ).length;

  // Count system tabs that are accessible
  const systemTabCount = ["catalog", "logs", "scheduler"].filter(
    (tab) => accessibleTabs.includes(tab)
  ).length;

  const handleLogout = async () => {
    await logout();
    router.push("/login");
  };

  // Show loading while checking auth
  if (isLoading) {
    return <AppInitSkeleton />;
  }

  // Don't render if auth is required and user is not logged in
  if (authEnabled && !user) {
    return null;
  }

  return (
    <TerminalProvider>
      <EventHubProvider>
        <Tabs value={activeTab} onValueChange={handleTabChange} className="h-screen flex flex-col bg-background">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:absolute focus:top-4 focus:left-4 focus:z-50 bg-primary text-primary-foreground px-4 py-2 rounded"
      >
        Skip to main content
      </a>

      {/* Auth Disabled Banner */}
      {!authEnabled && (
        <Alert className="rounded-none border-x-0 border-t-0 bg-yellow-500/10 border-yellow-500/50">
          <ShieldAlert className="h-4 w-4 text-yellow-600" />
          <AlertDescription className="text-yellow-700 dark:text-yellow-400">
            Authentication is disabled. All users have full access to all features.
          </AlertDescription>
        </Alert>
      )}

      {/* Header */}
      <header className="border-b flex-shrink-0">
        <div className="px-4 py-2 flex items-center justify-between overflow-x-auto">
          {/* Left: App Menu (with Home icon) + Workload Tabs */}
          <div className="flex items-center gap-4 min-w-0">
            <AppMenu onHomeClick={() => handleTabChange("home")} />
            {workloadTabCount > 0 && (
              <TabsList className={`grid w-fit`} style={{ gridTemplateColumns: `repeat(${workloadTabCount}, minmax(0, 1fr))` }}>
                {canRead("ingestion") && (
                  <TabsTrigger value="ingestion" className="flex items-center gap-2">
                    <Upload className="h-4 w-4" />
                    <span className="hidden lg:inline">Ingestion</span>
                  </TabsTrigger>
                )}
                {canRead("wrangling") && (
                  <TabsTrigger value="wrangling" className="flex items-center gap-2">
                    <LassoIcon className="h-4 w-4" />
                    <span className="hidden lg:inline">Wrangling</span>
                  </TabsTrigger>
                )}
                {canRead("query") && (
                  <TabsTrigger value="query" className="flex items-center gap-2">
                    <Search className="h-4 w-4" />
                    <span className="hidden lg:inline">Query</span>
                  </TabsTrigger>
                )}
                {canRead("bi") && (
                  <TabsTrigger value="bi" className="flex items-center gap-2">
                    <BarChart3 className="h-4 w-4" />
                    <span className="hidden lg:inline">Insights</span>
                  </TabsTrigger>
                )}
                {canRead("query") && (
                  <TabsTrigger value="functions" className="flex items-center gap-2">
                    <FunctionSquare className="h-4 w-4" />
                    <span className="hidden lg:inline">Functions</span>
                  </TabsTrigger>
                )}
                {canRead("workspaces") && (
                  <TabsTrigger value="workspaces" className="flex items-center gap-2">
                    <Cpu className="h-4 w-4" />
                    <span className="hidden lg:inline">Workspaces</span>
                  </TabsTrigger>
                )}
              </TabsList>
            )}
          </div>

          {/* Right: System Tabs + API Status + User Menu + Theme Toggle */}
          <div className="flex items-center gap-2 min-w-0">
            {systemTabCount > 0 && (
              <TabsList className={`grid w-fit`} style={{ gridTemplateColumns: `repeat(${systemTabCount}, minmax(0, 1fr))` }}>
                {canRead("catalog") && (
                  <TabsTrigger value="catalog" className="flex items-center gap-2">
                    <Database className="h-4 w-4" />
                    <span className="hidden lg:inline">Neutron</span>
                  </TabsTrigger>
                )}
                {canRead("logs") && (
                  <TabsTrigger value="logs" className="flex items-center gap-2">
                    <FileText className="h-4 w-4" />
                    <span className="hidden lg:inline">Logs</span>
                  </TabsTrigger>
                )}
                {canRead("scheduler") && (
                  <TabsTrigger value="scheduler" className="flex items-center gap-2">
                    <Calendar className={`h-4 w-4 transition-colors duration-300 ${schedulerActive ? "text-green-500" : ""}`} />
                    <span className="hidden lg:inline">Scheduler</span>
                  </TabsTrigger>
                )}
              </TabsList>
            )}
            <button
              onClick={() => setStorageDialogOpen(true)}
              className="bg-muted inline-flex h-9 items-center justify-center rounded-lg px-3 gap-2 text-sm hover:bg-muted/80 transition-colors cursor-pointer"
              title="View storage breakdown"
            >
              <HardDrive className="h-4 w-4 text-muted-foreground" />
              <span className="text-muted-foreground font-medium">
                {storageInfo ? storageInfo.size.formatted : "..."}
              </span>
            </button>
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
              <span className="text-muted-foreground font-medium">
                {apiStatus === "checking" ? "Checking..." : apiStatus === "online" ? "API Online" : "API Offline"}
              </span>
            </div>
            {/* Terminal */}
            <TerminalButton />
            {/* Notifications */}
            <NotificationBell />
            {/* User Menu */}
            {authEnabled && user && (
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button variant="ghost" size="sm" className="h-9 gap-2">
                    <User className="h-4 w-4" />
                    <span className="max-w-[100px] truncate">
                      {user.display_name || user.email}
                    </span>
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end" className="w-56">
                  <DropdownMenuLabel className="font-normal">
                    <div className="flex flex-col space-y-1">
                      <p className="text-sm font-medium leading-none">
                        {user.display_name || "User"}
                      </p>
                      <p className="text-xs leading-none text-muted-foreground">
                        {user.email}
                      </p>
                      {user.role && (
                        <p className="text-xs leading-none text-muted-foreground">
                          Role: {user.role.name}
                        </p>
                      )}
                    </div>
                  </DropdownMenuLabel>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem onClick={openGistsWindow}>
                    <Code className="mr-2 h-4 w-4" />
                    My Gists
                  </DropdownMenuItem>
                  <DropdownMenuItem onClick={() => router.push("/domains")}>
                    <Network className="mr-2 h-4 w-4" />
                    Domain Modeling
                  </DropdownMenuItem>
                  <DropdownMenuItem onClick={() => router.push("/settings")}>
                    <Settings className="mr-2 h-4 w-4" />
                    Settings
                  </DropdownMenuItem>
                  {/* Admin-only links */}
                  {(canRead("user_management") || canRead("configurations") || canRead("compute")) && (
                    <>
                      <DropdownMenuSeparator />
                      {canRead("configurations") && (
                        <DropdownMenuItem onClick={() => router.push("/configurations")}>
                          <Sliders className="mr-2 h-4 w-4" />
                          Configurations
                        </DropdownMenuItem>
                      )}
                      {canRead("compute") && (
                        <DropdownMenuItem onClick={() => router.push("/compute")}>
                          <Cpu className="mr-2 h-4 w-4" />
                          Compute
                        </DropdownMenuItem>
                      )}
                      {canRead("user_management") && (
                        <DropdownMenuItem onClick={() => router.push("/user-management")}>
                          <Users className="mr-2 h-4 w-4" />
                          User Management
                        </DropdownMenuItem>
                      )}
                      {canRead("shield") && (
                        <DropdownMenuItem onClick={() => router.push("/settings/data-policies")}>
                          <ShieldAlert className="mr-2 h-4 w-4" />
                          Data Policies
                        </DropdownMenuItem>
                      )}
                      {user?.is_super_admin && (
                        <DropdownMenuItem onClick={() => router.push("/infrastructure")}>
                          <Server className="mr-2 h-4 w-4" />
                          Infrastructure
                        </DropdownMenuItem>
                      )}
                    </>
                  )}
                  <DropdownMenuSeparator />
                  <DropdownMenuItem onClick={handleLogout} className="text-red-600 focus:text-red-600">
                    <LogOut className="mr-2 h-4 w-4" />
                    Sign out
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            )}
            <div className="bg-muted inline-flex h-9 items-center justify-center rounded-lg p-[3px]">
              <ThemeToggle />
            </div>
          </div>
        </div>
      </header>

      {/* Main Content */}
      <main id="main-content" tabIndex={-1} className="px-4 py-4 flex-1 overflow-hidden">
        <TabsContent value="home" className="h-full overflow-hidden mt-0">
          <ErrorBoundary name="Home">
            <HomeTab onNavigate={handleTabChange} />
          </ErrorBoundary>
        </TabsContent>

        {canRead("catalog") && (
          <TabsContent value="catalog" className="h-full overflow-hidden mt-0">
            <ErrorBoundary name="Catalog">
              <CatalogTab onNavigateToQuery={handleNavigateToQuery} />
            </ErrorBoundary>
          </TabsContent>
        )}

        {canRead("ingestion") && (
          <TabsContent value="ingestion" className="h-full overflow-hidden mt-0">
            <ErrorBoundary name="Ingestion">
              <IngestionTab />
            </ErrorBoundary>
          </TabsContent>
        )}

        {canRead("wrangling") && (
          <TabsContent value="wrangling" className="h-full overflow-hidden mt-0">
            <ErrorBoundary name="Wrangling">
              <WranglingTab />
            </ErrorBoundary>
          </TabsContent>
        )}

        {canRead("query") && (
          <TabsContent value="query" className="h-full overflow-hidden mt-0">
            <ErrorBoundary name="Query">
              <QueryTab initialSql={queryInitSql} onInitialSqlConsumed={() => setQueryInitSql(null)} />
            </ErrorBoundary>
          </TabsContent>
        )}

        {canRead("bi") && (
          <TabsContent value="bi" className="h-full overflow-hidden mt-0">
            <ErrorBoundary name="Insights">
              <BiTab />
            </ErrorBoundary>
          </TabsContent>
        )}

        {canRead("query") && (
          <TabsContent value="functions" className="h-full overflow-hidden mt-0">
            <ErrorBoundary name="Functions">
              <FunctionsTab />
            </ErrorBoundary>
          </TabsContent>
        )}

        {canRead("workspaces") && (
          <TabsContent value="workspaces" className="h-full overflow-hidden mt-0">
            <ErrorBoundary name="Workspaces">
              <WorkspacesTab />
            </ErrorBoundary>
          </TabsContent>
        )}

        {canRead("logs") && (
          <TabsContent value="logs" className="h-full overflow-hidden mt-0">
            <ErrorBoundary name="Logs">
              <LogsTab />
            </ErrorBoundary>
          </TabsContent>
        )}

        {canRead("scheduler") && (
          <TabsContent value="scheduler" className="h-full overflow-hidden mt-0">
            <ErrorBoundary name="Scheduler">
              <SchedulerTab initialJobId={searchParams.get("job")} />
            </ErrorBoundary>
          </TabsContent>
        )}
      </main>

      {/* Terminal Panel */}
      <TerminalPanel />

      {/* Storage Breakdown Dialog */}
      <StorageBreakdownDialog
        open={storageDialogOpen}
        onOpenChange={setStorageDialogOpen}
        onRefreshed={fetchStorage}
      />

      {/* Keyboard Shortcuts Dialog */}
      <KeyboardShortcutsDialog
        open={shortcutsDialogOpen}
        onOpenChange={setShortcutsDialogOpen}
      />
        </Tabs>
        <ActivityFeedPanel />
      </EventHubProvider>
    </TerminalProvider>
  );
}
