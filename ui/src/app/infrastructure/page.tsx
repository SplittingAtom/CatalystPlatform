"use client";

import { useEffect, useState, useCallback } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  ArrowLeft,
  Box,
  Container,
  Layers,
  Loader2,
  Server,
  Shield,
  ShieldAlert,
} from "lucide-react";
import { Card, CardContent } from "@/components/ui/card";
import { ThemeToggle } from "@/components/theme-toggle";
import { AppMenu } from "@/components/app-menu";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { useAuth } from "@/components/auth/auth-provider";
import { RequireSuperAdmin } from "@/components/auth/permission-gate";
import { getInfrastructureStatus } from "@/lib/infrastructure-api";
import {
  ContainersTab,
  DeploymentsTab,
  NodesTab,
  PodsTab,
  StacksTab,
} from "./components";
import type { InfrastructureStatus } from "@/types/infrastructure";

export default function InfrastructurePage() {
  const router = useRouter();
  const { user, isLoading, authEnabled } = useAuth();
  const [status, setStatus] = useState<InfrastructureStatus | null>(null);
  const [statusLoading, setStatusLoading] = useState(true);

  // Docker-mode tab state
  const [selectedStack, setSelectedStack] = useState<string | null>(null);
  const [dockerTab, setDockerTab] = useState("stacks");

  // K8s-mode tab state
  const [k8sTab, setK8sTab] = useState("pods");

  // Redirect to login if auth is enabled and user is not logged in
  useEffect(() => {
    if (!isLoading && authEnabled && !user) {
      router.push("/login");
    }
  }, [isLoading, authEnabled, user, router]);

  // Load infrastructure status
  useEffect(() => {
    if (isLoading) return;
    const loadStatus = async () => {
      const result = await getInfrastructureStatus();
      if (result.data) {
        setStatus(result.data);
      }
      setStatusLoading(false);
    };
    loadStatus();
  }, [isLoading]);

  const handleSelectStack = useCallback((stackName: string) => {
    setSelectedStack(stackName);
    setDockerTab("containers");
  }, []);

  const handleClearStackFilter = useCallback(() => {
    setSelectedStack(null);
  }, []);

  if (isLoading || statusLoading) {
    return (
      <div className="h-screen flex items-center justify-center bg-background">
        <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
      </div>
    );
  }

  const mode = status?.mode ?? "disabled";
  const versionLabel =
    mode === "k8s" && status?.k8s_version
      ? `Kubernetes ${status.k8s_version}`
      : mode === "docker" && status?.docker_version
        ? `Docker ${status.docker_version}`
        : null;
  const subtitle =
    mode === "k8s"
      ? "Monitor Kubernetes cluster nodes, deployments, and pods"
      : mode === "docker"
        ? "Monitor Docker containers and stacks"
        : "Infrastructure module is disabled";

  return (
    <div className="h-screen flex flex-col bg-background">
      {/* Auth Disabled Banner */}
      {!authEnabled && (
        <Alert className="rounded-none border-x-0 border-t-0 bg-yellow-500/10 border-yellow-500/50">
          <ShieldAlert className="h-4 w-4 text-yellow-600" />
          <AlertDescription className="text-yellow-700 dark:text-yellow-400">
            Authentication is disabled. Infrastructure management is available to all users.
          </AlertDescription>
        </Alert>
      )}

      {/* Header */}
      <header className="border-b flex-shrink-0">
        <div className="px-4 py-3 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <AppMenu />
          </div>
          <div className="flex items-center gap-4">
            <ThemeToggle />
          </div>
        </div>
      </header>

      <main className="flex-1 overflow-auto p-6">
        <div className="max-w-7xl mx-auto">
          <Link
            href="/"
            className="inline-flex items-center gap-2 text-sm text-muted-foreground hover:text-foreground mb-6"
          >
            <ArrowLeft className="h-4 w-4" />
            Back to Dashboard
          </Link>

          <div className="flex items-center gap-3 mb-6">
            <Server className="h-8 w-8 text-primary" />
            <div>
              <h1 className="text-2xl font-bold">Infrastructure</h1>
              <p className="text-muted-foreground">
                {subtitle}
                {versionLabel && (
                  <span className="ml-2 text-xs">({versionLabel})</span>
                )}
              </p>
            </div>
          </div>

          {mode === "disabled" ? (
            <Card>
              <CardContent className="py-12 text-center space-y-4">
                <ShieldAlert className="h-16 w-16 mx-auto text-yellow-500" />
                <h2 className="text-xl font-semibold">Infrastructure Module Disabled</h2>
                <p className="text-muted-foreground max-w-md mx-auto">
                  Set the{" "}
                  <code className="bg-muted px-1 py-0.5 rounded">infrastructure_mode</code>{" "}
                  config to <code className="bg-muted px-1 py-0.5 rounded">k8s</code> or{" "}
                  <code className="bg-muted px-1 py-0.5 rounded">docker</code> to enable.
                </p>
              </CardContent>
            </Card>
          ) : mode === "docker" && !status?.docker_available ? (
            <Card>
              <CardContent className="py-12 text-center space-y-4">
                <Container className="h-16 w-16 mx-auto text-muted-foreground" />
                <h2 className="text-xl font-semibold">Docker Not Available</h2>
                <p className="text-muted-foreground max-w-md mx-auto">
                  Unable to connect to the Docker daemon. Make sure Docker is running and
                  the API has access to the Docker socket.
                </p>
              </CardContent>
            </Card>
          ) : mode === "k8s" && !status?.k8s_available ? (
            <Card>
              <CardContent className="py-12 text-center space-y-4">
                <Box className="h-16 w-16 mx-auto text-muted-foreground" />
                <h2 className="text-xl font-semibold">Kubernetes API Not Reachable</h2>
                <p className="text-muted-foreground max-w-md mx-auto">
                  The API pod could not authenticate to the cluster. Check the
                  catalyst-compute-controller ServiceAccount and its ClusterRoleBinding.
                </p>
              </CardContent>
            </Card>
          ) : (
            <RequireSuperAdmin
              fallback={
                <Card>
                  <CardContent className="py-12 text-center space-y-4">
                    <Shield className="h-16 w-16 mx-auto text-muted-foreground" />
                    <h2 className="text-xl font-semibold">Access Denied</h2>
                    <p className="text-muted-foreground max-w-md mx-auto">
                      You need super admin privileges to access infrastructure management.
                    </p>
                  </CardContent>
                </Card>
              }
            >
              {mode === "k8s" ? (
                <Tabs value={k8sTab} onValueChange={setK8sTab} className="space-y-4">
                  <TabsList className="grid w-full max-w-lg grid-cols-3">
                    <TabsTrigger value="pods" className="flex items-center gap-2">
                      <Box className="h-4 w-4" />
                      Pods
                    </TabsTrigger>
                    <TabsTrigger value="deployments" className="flex items-center gap-2">
                      <Layers className="h-4 w-4" />
                      Deployments
                    </TabsTrigger>
                    <TabsTrigger value="nodes" className="flex items-center gap-2">
                      <Server className="h-4 w-4" />
                      Nodes
                    </TabsTrigger>
                  </TabsList>
                  <TabsContent value="pods" className="mt-4">
                    <PodsTab />
                  </TabsContent>
                  <TabsContent value="deployments" className="mt-4">
                    <DeploymentsTab />
                  </TabsContent>
                  <TabsContent value="nodes" className="mt-4">
                    <NodesTab />
                  </TabsContent>
                </Tabs>
              ) : (
                <Tabs value={dockerTab} onValueChange={setDockerTab} className="space-y-4">
                  <TabsList className="grid w-full max-w-md grid-cols-2">
                    <TabsTrigger value="stacks" className="flex items-center gap-2">
                      <Layers className="h-4 w-4" />
                      Stacks
                    </TabsTrigger>
                    <TabsTrigger value="containers" className="flex items-center gap-2">
                      <Container className="h-4 w-4" />
                      Containers
                    </TabsTrigger>
                  </TabsList>
                  <TabsContent value="stacks" className="mt-4">
                    <StacksTab onSelectStack={handleSelectStack} />
                  </TabsContent>
                  <TabsContent value="containers" className="mt-4">
                    <ContainersTab
                      filterStack={selectedStack || undefined}
                      onClearStackFilter={handleClearStackFilter}
                    />
                  </TabsContent>
                </Tabs>
              )}
            </RequireSuperAdmin>
          )}
        </div>
      </main>
    </div>
  );
}
