"use client";

import { useState, useEffect } from "react";
import Link from "next/link";
import { ArrowLeft, Settings, Save, RefreshCw, Database, Cloud, Shield, Cog, Flag, FileText } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ThemeToggle } from "@/components/theme-toggle";
import { AppMenu } from "@/components/app-menu";
import { ConfigList, ConfigHistory, FeatureFlags, AuditLog } from "@/components/config";

interface S3Config {
  endpoint: string;
  access_key: string;
  secret_key: string;
  bucket: string;
  region: string;
}

interface CatalogConfig {
  name: string;
  db_backend: string;
  db_path: string | null;
  pg_host: string | null;
  pg_port: number | null;
  pg_database: string | null;
  pg_user: string | null;
}

interface ConfigResponse {
  s3: S3Config;
  catalog: CatalogConfig;
}

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export default function ConfigurationsPage() {
  const [config, setConfig] = useState<ConfigResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [apiStatus, setApiStatus] = useState<"checking" | "online" | "offline">("checking");

  // Form state
  const [s3Endpoint, setS3Endpoint] = useState("");
  const [s3AccessKey, setS3AccessKey] = useState("");
  const [s3SecretKey, setS3SecretKey] = useState("");
  const [s3SecretKeyChanged, setS3SecretKeyChanged] = useState(false);
  const [s3Bucket, setS3Bucket] = useState("");
  const [s3Region, setS3Region] = useState("");
  const [catalogName, setCatalogName] = useState("");
  const [catalogDbBackend, setCatalogDbBackend] = useState("");
  const [catalogDbPath, setCatalogDbPath] = useState("");
  const [catalogPgHost, setCatalogPgHost] = useState("");
  const [catalogPgPort, setCatalogPgPort] = useState("");
  const [catalogPgDatabase, setCatalogPgDatabase] = useState("");
  const [catalogPgUser, setCatalogPgUser] = useState("");
  const [pgStatus, setPgStatus] = useState<"checking" | "online" | "offline" | "not_configured">("checking");
  const [pgStatusError, setPgStatusError] = useState<string | null>(null);

  // Config history view state
  const [historyConfigKey, setHistoryConfigKey] = useState<string | null>(null);

  useEffect(() => {
    loadConfig();
  }, []);

  async function checkPostgresStatus() {
    setPgStatus("checking");
    setPgStatusError(null);
    try {
      const response = await fetch(`${API_BASE}/config/postgres/status`);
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
      const response = await fetch(`${API_BASE}/config`);
      if (response.ok) {
        const data = await response.json();
        setConfig(data);
        setApiStatus("online");

        // Populate form
        setS3Endpoint(data.s3?.endpoint || "");
        setS3AccessKey(data.s3?.access_key || "");
        setS3SecretKey(""); // Don't populate masked value, leave empty
        setS3SecretKeyChanged(false);
        setS3Bucket(data.s3?.bucket || "");
        setS3Region(data.s3?.region || "");
        setCatalogName(data.catalog?.name || "");
        setCatalogDbBackend(data.catalog?.db_backend || "sqlite");
        setCatalogDbPath(data.catalog?.db_path || "");
        setCatalogPgHost(data.catalog?.pg_host || "");
        setCatalogPgPort(data.catalog?.pg_port?.toString() || "5432");
        setCatalogPgDatabase(data.catalog?.pg_database || "");
        setCatalogPgUser(data.catalog?.pg_user || "");

        // Check PostgreSQL status if using PostgreSQL backend
        if (data.catalog?.db_backend === "postgresql") {
          checkPostgresStatus();
        } else {
          setPgStatus("not_configured");
        }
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

  async function handleSaveS3() {
    setSaving(true);
    setError(null);
    setSuccess(null);

    try {
      const response = await fetch(`${API_BASE}/config/s3`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          endpoint: s3Endpoint,
          access_key: s3AccessKey,
          secret_key: s3SecretKeyChanged ? s3SecretKey : null, // Only send if changed
          bucket: s3Bucket,
          region: s3Region,
        }),
      });

      if (response.ok) {
        setSuccess("S3 configuration saved successfully");
        loadConfig();
      } else {
        const data = await response.json();
        setError(data.detail || "Failed to save configuration");
      }
    } catch {
      setError("Failed to save configuration");
    }

    setSaving(false);
  }

  async function handleTestConnection() {
    setError(null);
    setSuccess(null);

    try {
      const response = await fetch(`${API_BASE}/config/s3/test`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          endpoint: s3Endpoint,
          access_key: s3AccessKey,
          secret_key: s3SecretKeyChanged ? s3SecretKey : null, // Only send if changed
          bucket: s3Bucket,
          region: s3Region,
        }),
      });

      const data = await response.json();
      if (data.success) {
        setSuccess("Connection test successful!");
      } else {
        setError(data.error || "Connection test failed");
      }
    } catch {
      setError("Connection test failed");
    }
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

          {success && (
            <Alert className="mb-4 border-green-500">
              <AlertDescription className="text-green-600">{success}</AlertDescription>
            </Alert>
          )}

          <Tabs defaultValue="storage" className="space-y-6">
            <TabsList className="flex flex-wrap h-auto gap-1">
              <TabsTrigger value="storage" className="flex items-center gap-2">
                <Cloud className="h-4 w-4" />
                Storage (S3)
              </TabsTrigger>
              <TabsTrigger value="catalog" className="flex items-center gap-2">
                <Database className="h-4 w-4" />
                Catalog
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
            </TabsList>

            <TabsContent value="storage">
              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2">
                    <Cloud className="h-5 w-5" />
                    S3 Storage Configuration
                  </CardTitle>
                  <CardDescription>
                    Configure the S3-compatible storage backend for data files.
                    Changes require an API restart to take effect.
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-4">
                  {loading ? (
                    <div className="text-center py-8 text-muted-foreground">
                      Loading configuration...
                    </div>
                  ) : (
                    <>
                      <div className="grid grid-cols-2 gap-4">
                        <div className="col-span-2">
                          <label className="text-sm font-medium">S3 Endpoint URL</label>
                          <Input
                            placeholder="http://localhost:9000"
                            value={s3Endpoint}
                            onChange={(e) => setS3Endpoint(e.target.value)}
                          />
                          <p className="text-xs text-muted-foreground mt-1">
                            The URL of your S3-compatible storage (MinIO, AWS S3, etc.)
                          </p>
                        </div>
                        <div>
                          <label className="text-sm font-medium">Access Key</label>
                          <Input
                            placeholder="Access key"
                            value={s3AccessKey}
                            onChange={(e) => setS3AccessKey(e.target.value)}
                          />
                        </div>
                        <div>
                          <label className="text-sm font-medium">Secret Key</label>
                          <Input
                            type="password"
                            placeholder={s3SecretKeyChanged ? "Enter new secret key" : "Leave empty to use existing"}
                            value={s3SecretKey}
                            onChange={(e) => {
                              setS3SecretKey(e.target.value);
                              setS3SecretKeyChanged(true);
                            }}
                          />
                          <p className="text-xs text-muted-foreground mt-1">
                            {s3SecretKeyChanged ? "New secret key will be used" : "Leave empty to keep current secret key"}
                          </p>
                        </div>
                        <div>
                          <label className="text-sm font-medium">Bucket Name</label>
                          <Input
                            placeholder="data"
                            value={s3Bucket}
                            onChange={(e) => setS3Bucket(e.target.value)}
                          />
                        </div>
                        <div>
                          <label className="text-sm font-medium">Region</label>
                          <Input
                            placeholder="us-east-1"
                            value={s3Region}
                            onChange={(e) => setS3Region(e.target.value)}
                          />
                        </div>
                      </div>

                      <div className="flex items-center gap-2 pt-4 border-t">
                        <Button onClick={handleSaveS3} disabled={saving}>
                          <Save className="h-4 w-4 mr-2" />
                          {saving ? "Saving..." : "Save Configuration"}
                        </Button>
                        <Button variant="outline" onClick={handleTestConnection}>
                          <RefreshCw className="h-4 w-4 mr-2" />
                          Test Connection
                        </Button>
                      </div>

                      <div className="mt-4 p-4 bg-muted rounded-lg">
                        <h4 className="text-sm font-medium mb-2">Environment Variables</h4>
                        <p className="text-xs text-muted-foreground mb-2">
                          You can also set these values via environment variables on the API server:
                        </p>
                        <div className="font-mono text-xs space-y-1">
                          <div>
                            <Badge variant="outline" className="mr-2">S3_ENDPOINT</Badge>
                            {s3Endpoint || "(not set)"}
                          </div>
                          <div>
                            <Badge variant="outline" className="mr-2">S3_ACCESS_KEY</Badge>
                            {s3AccessKey ? "****" + s3AccessKey.slice(-4) : "(not set)"}
                          </div>
                          <div>
                            <Badge variant="outline" className="mr-2">S3_SECRET_KEY</Badge>
                            {s3SecretKey ? "********" : "(not set)"}
                          </div>
                          <div>
                            <Badge variant="outline" className="mr-2">S3_BUCKET</Badge>
                            {s3Bucket || "(not set)"}
                          </div>
                          <div>
                            <Badge variant="outline" className="mr-2">S3_REGION</Badge>
                            {s3Region || "(not set)"}
                          </div>
                        </div>
                      </div>
                    </>
                  )}
                </CardContent>
              </Card>
            </TabsContent>

            <TabsContent value="catalog">
              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2">
                    <Database className="h-5 w-5" />
                    Iceberg Catalog Configuration
                  </CardTitle>
                  <CardDescription>
                    Configure the Apache Iceberg catalog for metadata management.
                  </CardDescription>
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
                        <Badge variant={catalogDbBackend === "postgresql" ? "default" : "secondary"}>
                          {catalogDbBackend === "postgresql" ? "PostgreSQL" : "SQLite"}
                        </Badge>
                        {catalogDbBackend === "postgresql" && (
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
                        )}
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

                        {catalogDbBackend === "postgresql" ? (
                          <>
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
                              PostgreSQL is the production database backend. To modify settings, update the .env file and restart the API server.
                            </p>
                          </>
                        ) : (
                          <div>
                            <label className="text-sm font-medium">Database Path</label>
                            <Input
                              placeholder="/path/to/catalog.db"
                              value={catalogDbPath}
                              readOnly
                              className="bg-muted"
                            />
                            <p className="text-xs text-muted-foreground mt-1">
                              Path to the SQLite database file for catalog metadata
                            </p>
                          </div>
                        )}
                      </div>

                      <div className="mt-4 p-4 bg-muted rounded-lg">
                        <h4 className="text-sm font-medium mb-2">Environment Variables</h4>
                        <div className="font-mono text-xs space-y-1">
                          <div>
                            <Badge variant="outline" className="mr-2">CATALOG_NAME</Badge>
                            {catalogName || "(not set)"}
                          </div>
                          <div>
                            <Badge variant="outline" className="mr-2">CATALOG_DB_BACKEND</Badge>
                            {catalogDbBackend || "sqlite"}
                          </div>
                          {catalogDbBackend === "postgresql" ? (
                            <>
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
                            </>
                          ) : (
                            <div>
                              <Badge variant="outline" className="mr-2">CATALOG_DB_PATH</Badge>
                              {catalogDbPath || "(not set)"}
                            </div>
                          )}
                        </div>
                      </div>
                    </>
                  )}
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
                    Security Settings
                  </CardTitle>
                  <CardDescription>
                    Authentication and authorization settings (coming soon).
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <div className="text-center py-12 text-muted-foreground">
                    <Shield className="h-12 w-12 mx-auto mb-4 opacity-50" />
                    <p>Authentication features are not yet implemented.</p>
                    <p className="text-sm mt-2">
                      This section will include API key management, OAuth configuration,
                      and role-based access control settings.
                    </p>
                  </div>
                </CardContent>
              </Card>
            </TabsContent>
          </Tabs>
        </div>
      </main>
    </div>
  );
}
