"use client";

import { useState } from "react";
import {
  Cloud,
  Cog,
  Database,
  FileText,
  Flag,
  HardDrive,
  HeartPulse,
  Server,
  Shield,
  Terminal,
} from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ConfigList, ConfigHistory, FeatureFlags, AuditLog } from "@/components/config";
import {
  StorageBuckets,
  NamespaceOverrides,
  WorkloadLogsConfig,
  UnstructuredDataConfig,
} from "@/components/storage";
import { ReactorsTab } from "@/components/reactors/reactors-tab";
import { DatabasesTab } from "@/components/databases";
import { EndpointSecurity } from "@/components/security";
import { TerminalConfigSection } from "@/components/settings/terminal";
import { HealthMonitorTab } from "@/components/health-monitor";
import { CatalogConfigCard } from "./catalog-config-card";

/**
 * System Configurations section of the Systems Admin UI: storage, catalog,
 * databases, reactors, app config, feature flags, audit log, security,
 * terminal, and health monitor tabs.
 */
export function ConfigurationsPanel() {
  // Config history view state
  const [historyConfigKey, setHistoryConfigKey] = useState<string | null>(null);

  // Storage sub-tab states
  const [icebergTab, setIcebergTab] = useState<"iceberg" | "overrides">("iceberg");
  const [otherStorageTab, setOtherStorageTab] = useState<"logs" | "unstructured">("logs");

  return (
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
        <CatalogConfigCard />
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
  );
}
