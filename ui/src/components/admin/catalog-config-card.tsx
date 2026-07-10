"use client";

import { useState, useEffect } from "react";
import { Archive, Database, RefreshCw } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { CatalogBackupDialog } from "@/components/catalog/catalog-backup-dialog";
import { IcebergTableDiscovery } from "@/components/storage";
import { getAuthToken } from "@/lib/api";
import { useAuth } from "@/components/auth/auth-provider";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

const getAuthHeaders = (): HeadersInit => {
  const token = getAuthToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
};

interface CatalogFormState {
  name: string;
  pgHost: string;
  pgPort: string;
  pgDatabase: string;
  pgUser: string;
}

const EMPTY_FORM: CatalogFormState = {
  name: "",
  pgHost: "",
  pgPort: "5432",
  pgDatabase: "",
  pgUser: "",
};

type PgStatus = "checking" | "online" | "offline" | "not_configured";

/**
 * Read-only view of the Neutron Iceberg catalog configuration with
 * PostgreSQL connectivity status, backup dialog, and table discovery.
 */
export function CatalogConfigCard() {
  const { isLoading: authLoading } = useAuth();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [form, setForm] = useState<CatalogFormState>(EMPTY_FORM);
  const [pgStatus, setPgStatus] = useState<PgStatus>("checking");
  const [pgStatusError, setPgStatusError] = useState<string | null>(null);
  const [backupDialogOpen, setBackupDialogOpen] = useState(false);

  // Wait for auth to be ready before loading config
  useEffect(() => {
    if (authLoading) return;
    loadConfig();
    // eslint-disable-next-line react-hooks/exhaustive-deps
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
        setForm({
          name: data.catalog?.name || "",
          pgHost: data.catalog?.pg_host || "",
          pgPort: data.catalog?.pg_port?.toString() || "5432",
          pgDatabase: data.catalog?.pg_database || "",
          pgUser: data.catalog?.pg_user || "",
        });
        checkPostgresStatus();
      } else {
        setError("Failed to load configuration");
      }
    } catch {
      setError("Cannot connect to API server");
    }
    setLoading(false);
  }

  return (
    <>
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
          {error && (
            <Alert variant="destructive">
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}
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
                    value={form.name}
                    readOnly
                    className="bg-muted"
                  />
                </div>

                <div className="grid grid-cols-2 gap-4">
                  <div>
                    <label className="text-sm font-medium">PostgreSQL Host</label>
                    <Input value={form.pgHost} readOnly className="bg-muted" />
                  </div>
                  <div>
                    <label className="text-sm font-medium">Port</label>
                    <Input value={form.pgPort} readOnly className="bg-muted" />
                  </div>
                  <div>
                    <label className="text-sm font-medium">Database</label>
                    <Input value={form.pgDatabase} readOnly className="bg-muted" />
                  </div>
                  <div>
                    <label className="text-sm font-medium">User</label>
                    <Input value={form.pgUser} readOnly className="bg-muted" />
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
                    {form.name || "(not set)"}
                  </div>
                  <div>
                    <Badge variant="outline" className="mr-2">CATALOG_PG_HOST</Badge>
                    {form.pgHost || "(not set)"}
                  </div>
                  <div>
                    <Badge variant="outline" className="mr-2">CATALOG_PG_PORT</Badge>
                    {form.pgPort || "5432"}
                  </div>
                  <div>
                    <Badge variant="outline" className="mr-2">CATALOG_PG_DATABASE</Badge>
                    {form.pgDatabase || "(not set)"}
                  </div>
                  <div>
                    <Badge variant="outline" className="mr-2">CATALOG_PG_USER</Badge>
                    {form.pgUser || "(not set)"}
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

      <CatalogBackupDialog
        open={backupDialogOpen}
        onOpenChange={setBackupDialogOpen}
      />
    </>
  );
}
