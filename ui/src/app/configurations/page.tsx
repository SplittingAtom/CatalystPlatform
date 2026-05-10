"use client";

import { useState, useEffect } from "react";
import Link from "next/link";
import { ArrowLeft, Settings, RefreshCw, Database, Cloud, Shield, Cog, Flag, FileText, Server, HardDrive, Archive, Terminal, HeartPulse } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ThemeToggle } from "@/components/theme-toggle";
import { AppMenu } from "@/components/app-menu";
import { ConfigList, ConfigHistory, FeatureFlags, AuditLog } from "@/components/config";
import { StorageBuckets, NamespaceOverrides, WorkloadLogsConfig, UnstructuredDataConfig, IcebergTableDiscovery } from "@/components/storage";
import { ReactorsTab } from "@/components/reactors/reactors-tab";
import { DatabasesTab } from "@/components/databases";
import { EndpointSecurity } from "@/components/security";
import { TerminalConfigSection } from "@/components/settings/terminal";
import { CatalogBackupDialog } from "@/components/catalog/catalog-backup-dialog";
import { HealthMonitorTab } from "@/components/health-monitor";
import { getAuthToken } from "@/lib/api";
import { useAuth } from "@/components/auth/auth-provider";

const getAuthHeaders = (): HeadersInit => {
  const token = getAuthToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
};

interface CatalogConfig {
  name: string;
  pg_host: string;
  pg_port: number;
  pg_database: string;
  pg_user: string;
}

interface ConfigResponse {
  catalog: CatalogConfig;
}

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export default function ConfigurationsPage() {
  const { isLoading: authLoading, user } = useAuth();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [apiStatus, setApiStatus] = useState<"checking" | "online" | "offline">("checking");

  // Catalog form state
  const [catalogName, setCatalogName] = useState("");
  const [catalogPgHost, setCatalogPgHost] = useState("");
  const [catalogPgPort, setCatalogPgPort] = useState("");
  const [catalogPgDatabase, setCatalogPgDatabase] = useState("");
  const [catalogPgUser, setCatalogPgUser] = useState("");
  const [pgStatus, setPgStatus] = useState<"checking" | "online" | "offline" | "not_configured">("checking");
  const [pgStatusError, setPgStatusError] = useState<string | null>(null);

  // Config history view state
  const [historyConfigKey, setHistoryConfigKey] = useState<string | null>(null);

  // Storage sub-tab states
  const [icebergTab, setIcebergTab] = useState<"iceberg" | "overrides">("iceberg");
  const [otherStorageTab, setOtherStorageTab] = useState<"logs" | "unstructured">("logs");

  // Catalog backup dialog state
  const [backupDialogOpen, setBackupDialogOpen] = useState(false);

  // Wait for auth to be ready before loading config
  useEffect(() => {
    if (authLoading) return;
    loadConfig();
  }, [authLoading]);

  async function checkPostgresStatus() {
    setPgStatus("checking");
    setPgStatusError(null);
    try {
      const response = await fetch(`${API_BASE}/config/postgres/status`, {
        headers: getAuthHeaders(),
      });
      const data = await response.json();
      if (data.success) {
        setPgStatus("online");
      } else if (data.error?.includes("not configured")) {
        setPgStatus("not_configured");
      } else {
        setPgStatus("offline");
        setPgStatusError(data.error || "Connection failed");
      }
    } catch {
      setPgStatus("offline");
      setPgStatusError("Failed to check PostgreSQL status");
    }
  }

  async function loadConfig() {
    setLoading(true);
    setError(null);
    try {
      const response = await fetch(`${API_BASE}/config`, {
        headers: getAuthHeaders(),
      });
      if (response.ok) {
        const data = await response.json();
        setApiStatus("online");

        // Populate catalog form
        setCatalogName(data.catalog?.name || "");
        setCatalogPgHost(data.catalog?.pg_host || "");
        setCatalogPgPort(data.catalog?.pg_port?.toString() || "5432");
        setCatalogPgDatabase(data.catalog?.pg_database || "");
        setCatalogPgUser(data.catalog?.pg_user || "");

        // Check PostgreSQL status
        checkPostgresStatus();
      } else {
        setApiStatus("offline");
        setError("Failed to load configuration");
      }
    } catch {
      setApiStatus("offline");
      setError("Cannot connect to API server");
    }
    setLoading(false);
  }

  return (
    <div className="h-screen flex flex-col bg-background">
      {/* Header */}
      <header className="border-b flex-shrink-0">
        <div className="px-4 py-3 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <AppMenu />
          </div>
          <div className="flex items-center gap-4">
            <div className="flex items-center gap-2 text-sm">
              <span
                className={`h-2 w-2 rounded-full ${
                  apiStatus === "online"
                    ? "bg-green-500"
                    : apiStatus === "offline"
                    ? "bg-red-500"
                    : "bg-yellow-500"
                }`}
              />
              <span className="text-muted-foreground">
                API {apiStatus === "checking" ? "Checking..." : apiStatus}
              </span>
            </div>
            <ThemeToggle />
          </div>
        </div>
      </header>

      {/* Main Content */}
      <main className="flex-1 overflow-auto p-6">
        <div className="max-w-4xl mx-auto">
          {/* Back link */}
          <Link
            href="/"
            className="inline-flex items-center gap-2 text-sm text-muted-foreground hover:text-foreground mb-6"
          >
            <ArrowLeft className="h-4 w-4" />
            Back to Dashboard
          </Link>

          <div className="flex items-center gap-3 mb-6">
            <Settings className="h-8 w-8 text-primary" />
            <div>
              <h1 className="text-2xl font-bold">System Configurations</h1>
              <p className="text-muted-foreground">
                Manage platform settings and integrations
              </p>
            </div>
          </div>

          {error && (
            <Alert variant="destructive" className="mb-4">
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}

          <Tabs defaultValue="storage" className="space-y-6">
            <TabsList className="flex flex-wrap h-auto gap-1">
              <TabsTrigger value="storage" className="flex items-center gap-2">
                <Cloud className="h-4 w-4" />
                Storage
              </TabsTrigger>
              <TabsTrigger value="catalog" className="flex items-center gap-2">
                <Database className="h-4 w-4" />
                Catalog
              </TabsTrigger>
              <TabsTrigger value="databases" className="flex items-center gap-2">
                <HardDrive className="h-4 w-4" />
                Databases
              </TabsTrigger>
              <TabsTrigger value="reactors" className="flex items-center gap-2">
                <Server className="h-4 w-4" />
                Reactors
              </TabsTrigger>
              <TabsTrigger value="configs" className="flex items-center gap-2">
                <Cog className="h-4 w-4" />
                App Config
              </TabsTrigger>
              <TabsTrigger value="flags" className="flex items-center gap-2">
                <Flag className="h-4 w-4" />
                Feature Flags
              </TabsTrigger>
              <TabsTrigger value="audit" className="flex items-center gap-2">
                <FileText className="h-4 w-4" />
                Audit Log
              </TabsTrigger>
              <TabsTrigger value="security" className="flex items-center gap-2">
                <Shield className="h-4 w-4" />
                Security
              </TabsTrigger>
              <TabsTrigger value="terminal" className="flex items-center gap-2">
                <Terminal className="h-4 w-4" />
                Terminal
              </TabsTrigger>
              <TabsTrigger value="health-monitor" className="flex items-center gap-2">
                <HeartPulse className="h-4 w-4" />
                Health Monitor
              </TabsTrigger>
            </TabsList>

            <TabsContent value="storage" className="space-y-6">
              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2">
                    <Database className="h-5 w-5" />
                    Iceberg Storage Configuration
                  </CardTitle>
                  <CardDescription>
                    Manage S3 buckets and namespace routing for Apache Iceberg tables.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <Tabs value={icebergTab} onValueChange={(v) => setIcebergTab(v as "iceberg" | "overrides")}>
                    <TabsList className="mb-4">
                      <TabsTrigger value="iceberg">Iceberg Storage</TabsTrigger>
                      <TabsTrigger value="overrides">Namespace Overrides</TabsTrigger>
                    </TabsList>
                    <TabsContent value="iceberg" className="mt-0">
                      <StorageBuckets />
                    </TabsContent>
                    <TabsContent value="overrides" className="mt-0">
                      <NamespaceOverrides />
                    </TabsContent>
                  </Tabs>
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2">
                    <Cloud className="h-5 w-5" />
                    Other Storage
                  </CardTitle>
                  <CardDescription>
                    Configure storage for workload logs and unstructured data.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <Tabs value={otherStorageTab} onValueChange={(v) => setOtherStorageTab(v as "logs" | "unstructured")}>
                    <TabsList className="mb-4">
                      <TabsTrigger value="logs">Workload Logs</TabsTrigger>
                      <TabsTrigger value="unstructured">Unstructured Data</TabsTrigger>
                    </TabsList>
                    <TabsContent value="logs" className="mt-0">
                      <WorkloadLogsConfig />
                    </TabsContent>
                    <TabsContent value="unstructured" className="mt-0">
                      <UnstructuredDataConfig />
                    </TabsContent>
                  </Tabs>
                </CardContent>
              </Card>
            </TabsContent>

            <TabsContent value="catalog">
              <Card>
                <CardHeader>
                  <div className="flex items-center justify-between">
                    <div>
                      <CardTitle className="flex items-center gap-2">
                        <Database className="h-5 w-5" />
                        Neutron Catalog Configuration
                      </CardTitle>
                      <CardDescription>
                        Configure the Catalyst Neutron Iceberg catalog for metadata management.
                      </CardDescription>
                    </div>
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => setBackupDialogOpen(true)}
                      className="flex items-center gap-2"
                    >
                      <Archive className="h-4 w-4" />
                      Backup
                    </Button>
                  </div>
                </CardHeader>
                <CardContent className="space-y-4">
                  {loading ? (
                    <div className="text-center py-8 text-muted-foreground">
                      Loading configuration...
                    </div>
                  ) : (
                    <>
                      <div className="flex items-center gap-2 mb-4">
                        <span className="text-sm font-medium">Database Backend:</span>
                        <Badge variant="default">PostgreSQL</Badge>
                        <div className="flex items-center gap-2 ml-2">
                          <span
                            className={`h-2 w-2 rounded-full ${
                              pgStatus === "online"
                                ? "bg-green-500"
                                : pgStatus === "offline"
                                ? "bg-red-500"
                                : "bg-yellow-500"
                            }`}
                          />
                          <span className="text-sm text-muted-foreground">
                            {pgStatus === "checking" && "Checking..."}
                            {pgStatus === "online" && "Connected"}
                            {pgStatus === "offline" && (pgStatusError || "Disconnected")}
                          </span>
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={checkPostgresStatus}
                            className="h-6 px-2"
                          >
                            <RefreshCw className="h-3 w-3" />
                          </Button>
                        </div>
                      </div>

                      <div className="space-y-4">
                        <div>
                          <label className="text-sm font-medium">Catalog Name</label>
                          <Input
                            placeholder="catalyst"
                            value={catalogName}
                            readOnly
                            className="bg-muted"
                          />
                        </div>

                        <div className="grid grid-cols-2 gap-4">
                          <div>
                            <label className="text-sm font-medium">PostgreSQL Host</label>
                            <Input
                              value={catalogPgHost}
                              readOnly
                              className="bg-muted"
                            />
                          </div>
                          <div>
                            <label className="text-sm font-medium">Port</label>
                            <Input
                              value={catalogPgPort}
                              readOnly
                              className="bg-muted"
                            />
                          </div>
                          <div>
                            <label className="text-sm font-medium">Database</label>
                            <Input
                              value={catalogPgDatabase}
                              readOnly
                              className="bg-muted"
                            />
                          </div>
                          <div>
                            <label className="text-sm font-medium">User</label>
                            <Input
                              value={catalogPgUser}
                              readOnly
                              className="bg-muted"
                            />
                          </div>
                        </div>
                        <p className="text-xs text-muted-foreground">
                          To modify settings, update the .env file and restart the API server.
                        </p>
                      </div>

                      <div className="mt-4 p-4 bg-muted rounded-lg">
                        <h4 className="text-sm font-medium mb-2">Environment Variables</h4>
                        <div className="font-mono text-xs space-y-1">
                          <div>
                            <Badge variant="outline" className="mr-2">CATALOG_NAME</Badge>
                            {catalogName || "(not set)"}
                          </div>
                          <div>
                            <Badge variant="outline" className="mr-2">CATALOG_PG_HOST</Badge>
                            {catalogPgHost || "(not set)"}
                          </div>
                          <div>
                            <Badge variant="outline" className="mr-2">CATALOG_PG_PORT</Badge>
                            {catalogPgPort || "5432"}
                          </div>
                          <div>
                            <Badge variant="outline" className="mr-2">CATALOG_PG_DATABASE</Badge>
                            {catalogPgDatabase || "(not set)"}
                          </div>
                          <div>
                            <Badge variant="outline" className="mr-2">CATALOG_PG_USER</Badge>
                            {catalogPgUser || "(not set)"}
                          </div>
                        </div>
                      </div>
                    </>
                  )}
                </CardContent>
              </Card>
              <div className="mt-6">
                <IcebergTableDiscovery />
              </div>
            </TabsContent>

            <TabsContent value="databases">
              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2">
                    <HardDrive className="h-5 w-5" />
                    Database Health
                  </CardTitle>
                  <CardDescription>
                    Monitor health and metrics for platform PostgreSQL databases.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <DatabasesTab />
                </CardContent>
              </Card>
            </TabsContent>

            <TabsContent value="reactors">
              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2">
                    <Server className="h-5 w-5" />
                    Reactor Management
                  </CardTitle>
                  <CardDescription>
                    Monitor and manage distributed workload reactors for processing scheduled jobs.
                  </CardDescription>
                </CardHeader>
                <CardContent className="p-0">
                  <div className="h-[600px]">
                    <ReactorsTab />
                  </div>
                </CardContent>
              </Card>
            </TabsContent>

            <TabsContent value="configs">
              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2">
                    <Cog className="h-5 w-5" />
                    Application Configuration
                  </CardTitle>
                  <CardDescription>
                    Database-backed configuration with versioning and hot-reload support.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  {historyConfigKey ? (
                    <ConfigHistory
                      configKey={historyConfigKey}
                      onBack={() => setHistoryConfigKey(null)}
                    />
                  ) : (
                    <ConfigList
                      onViewHistory={(key) => setHistoryConfigKey(key)}
                    />
                  )}
                </CardContent>
              </Card>
            </TabsContent>

            <TabsContent value="flags">
              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2">
                    <Flag className="h-5 w-5" />
                    Feature Flags
                  </CardTitle>
                  <CardDescription>
                    Toggle features on or off without deploying code changes.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <FeatureFlags />
                </CardContent>
              </Card>
            </TabsContent>

            <TabsContent value="audit">
              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2">
                    <FileText className="h-5 w-5" />
                    Configuration Audit Log
                  </CardTitle>
                  <CardDescription>
                    Track all configuration changes with full audit trail.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <AuditLog />
                </CardContent>
              </Card>
            </TabsContent>

            <TabsContent value="security">
              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2">
                    <Shield className="h-5 w-5" />
                    Endpoint Authentication
                  </CardTitle>
                  <CardDescription>
                    Configure which API modules require authentication and which are publicly accessible.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <EndpointSecurity />
                </CardContent>
              </Card>
            </TabsContent>

            <TabsContent value="terminal">
              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2">
                    <Terminal className="h-5 w-5" />
                    Terminal Container
                  </CardTitle>
                  <CardDescription>
                    View and edit the terminal container configuration files, then rebuild and deploy.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <TerminalConfigSection />
                </CardContent>
              </Card>
            </TabsContent>

            <TabsContent value="health-monitor">
              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2">
                    <HeartPulse className="h-5 w-5" />
                    Health Monitor
                  </CardTitle>
                  <CardDescription>
                    System health checks with self-healing and 48-hour uptime history.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <HealthMonitorTab />
                </CardContent>
              </Card>
            </TabsContent>
          </Tabs>
        </div>
      </main>

      {/* Catalog Backup Dialog */}
      <CatalogBackupDialog
        open={backupDialogOpen}
        onOpenChange={setBackupDialogOpen}
      />
    </div>
  );
}
