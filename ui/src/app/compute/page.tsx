"use client";

import { useEffect } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowLeft, Cpu } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ThemeToggle } from "@/components/theme-toggle";
import { AppMenu } from "@/components/app-menu";
import { useAuth } from "@/components/auth/auth-provider";
import {
  RuntimesPanel,
  PackagesPanel,
  GitReposPanel,
  TemplatesPanel,
  StorageContainersPanel,
  ClusterPanel,
} from "@/components/compute";

export default function ComputeAdminPage() {
  const router = useRouter();
  const { isLoading, authEnabled, user, canRead } = useAuth();

  // Redirect to login or home if the caller can't see this admin surface.
  useEffect(() => {
    if (isLoading) return;
    if (authEnabled && !user) {
      router.push("/login");
      return;
    }
    if (!canRead("compute")) {
      router.push("/");
    }
  }, [isLoading, authEnabled, user, canRead, router]);

  if (isLoading || (authEnabled && !user)) {
    return (
      <div className="flex items-center justify-center h-screen text-muted-foreground">
        Loading…
      </div>
    );
  }

  if (!canRead("compute")) {
    return null;
  }

  return (
    <div className="h-screen flex flex-col bg-background">
      <header className="border-b flex-shrink-0">
        <div className="px-4 py-2 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <AppMenu onHomeClick={() => router.push("/")} />
            <Link
              href="/"
              className="text-sm text-muted-foreground hover:text-foreground flex items-center gap-1"
            >
              <ArrowLeft className="h-3.5 w-3.5" /> Back
            </Link>
            <h1 className="text-lg font-semibold flex items-center gap-2">
              <Cpu className="h-5 w-5" /> Compute
            </h1>
          </div>
          <div className="flex items-center gap-2">
            <div className="bg-muted inline-flex h-9 items-center justify-center rounded-lg p-[3px]">
              <ThemeToggle />
            </div>
          </div>
        </div>
      </header>

      <main className="flex-1 overflow-hidden px-4 py-4">
        <div className="mb-4">
          <p className="text-sm text-muted-foreground max-w-2xl">
            Manage the catalog of workspace runtimes, reusable package bundles,
            git repos cloned on startup, and workspace templates. Users launch
            workspaces from the <b>Workspaces</b> tab using what you configure
            here.
          </p>
        </div>

        <Tabs defaultValue="runtimes" className="h-[calc(100%-3rem)] flex flex-col">
          <TabsList className="w-fit">
            <TabsTrigger value="runtimes">Runtimes</TabsTrigger>
            <TabsTrigger value="packages">Packages</TabsTrigger>
            <TabsTrigger value="git-repos">Git repos</TabsTrigger>
            <TabsTrigger value="templates">Templates</TabsTrigger>
            <TabsTrigger value="storage">Storage</TabsTrigger>
            <TabsTrigger value="cluster">Cluster</TabsTrigger>
          </TabsList>
          <div className="flex-1 overflow-y-auto mt-4 pr-1">
            <TabsContent value="runtimes" className="mt-0">
              <RuntimesPanel />
            </TabsContent>
            <TabsContent value="packages" className="mt-0">
              <PackagesPanel />
            </TabsContent>
            <TabsContent value="git-repos" className="mt-0">
              <GitReposPanel />
            </TabsContent>
            <TabsContent value="templates" className="mt-0">
              <TemplatesPanel />
            </TabsContent>
            <TabsContent value="storage" className="mt-0">
              <StorageContainersPanel />
            </TabsContent>
            <TabsContent value="cluster" className="mt-0">
              <ClusterPanel />
            </TabsContent>
          </div>
        </Tabs>
      </main>
    </div>
  );
}
