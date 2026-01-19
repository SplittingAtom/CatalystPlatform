"use client";

import { useState, useEffect } from "react";
import { Calendar, Database, FileText, Search, Upload, Wand2 } from "lucide-react";
import { AppMenu } from "@/components/app-menu";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ThemeToggle } from "@/components/theme-toggle";
import { CatalogTab } from "@/components/catalog/catalog-tab";
import { IngestionTab } from "@/components/ingestion/ingestion-tab";
import { WranglingTab } from "@/components/wrangling/wrangling-tab";
import { QueryTab } from "@/components/query/query-tab";
import { LogsTab } from "@/components/logs/logs-tab";
import { getHealth } from "@/lib/api";

const STORAGE_KEY = "catalyst-active-tab";
const VALID_TABS = ["catalog", "ingestion", "wrangling", "query", "logs", "scheduler"];

export default function Home() {
  const [apiStatus, setApiStatus] = useState<"checking" | "online" | "offline">(
    "checking"
  );
  const [activeTab, setActiveTab] = useState<string>("catalog");

  // Load saved tab from localStorage on mount
  useEffect(() => {
    const savedTab = localStorage.getItem(STORAGE_KEY);
    if (savedTab && VALID_TABS.includes(savedTab)) {
      setActiveTab(savedTab);
    }
  }, []);

  // Save tab to localStorage when it changes
  const handleTabChange = (value: string) => {
    setActiveTab(value);
    localStorage.setItem(STORAGE_KEY, value);
  };

  useEffect(() => {
    const checkHealth = async () => {
      const result = await getHealth();
      setApiStatus(result.data?.status === "healthy" ? "online" : "offline");
    };
    checkHealth();
    const interval = setInterval(checkHealth, 30000);
    return () => clearInterval(interval);
  }, []);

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
      <main className="px-4 py-4 flex-1 overflow-hidden">
        <Tabs value={activeTab} onValueChange={handleTabChange} className="h-full flex flex-col">
          <div className="flex items-center justify-between flex-shrink-0">
            {/* Persona Workload Modules - Left */}
            <TabsList className="grid w-fit grid-cols-4">
              <TabsTrigger value="catalog" className="flex items-center gap-2">
                <Database className="h-4 w-4" />
                Catalog
              </TabsTrigger>
              <TabsTrigger value="ingestion" className="flex items-center gap-2">
                <Upload className="h-4 w-4" />
                Ingestion
              </TabsTrigger>
              <TabsTrigger value="wrangling" className="flex items-center gap-2">
                <Wand2 className="h-4 w-4" />
                Wrangling
              </TabsTrigger>
              <TabsTrigger value="query" className="flex items-center gap-2">
                <Search className="h-4 w-4" />
                Query
              </TabsTrigger>
            </TabsList>

            {/* System Bar - Right */}
            <TabsList className="grid w-fit grid-cols-2">
              <TabsTrigger value="logs" className="flex items-center gap-2">
                <FileText className="h-4 w-4" />
                Logs
              </TabsTrigger>
              <TabsTrigger value="scheduler" disabled className="flex items-center gap-2">
                <Calendar className="h-4 w-4" />
                Scheduler
              </TabsTrigger>
            </TabsList>
          </div>

          <TabsContent value="catalog" className="flex-1 overflow-hidden mt-4">
            <CatalogTab />
          </TabsContent>

          <TabsContent value="ingestion" className="flex-1 overflow-hidden mt-4">
            <IngestionTab />
          </TabsContent>

          <TabsContent value="wrangling" className="flex-1 overflow-hidden mt-4">
            <WranglingTab />
          </TabsContent>

          <TabsContent value="query" className="flex-1 overflow-hidden mt-4">
            <QueryTab />
          </TabsContent>

          <TabsContent value="logs" className="flex-1 overflow-hidden mt-4">
            <LogsTab />
          </TabsContent>

          <TabsContent value="scheduler" className="flex-1 overflow-hidden mt-4">
            <div className="h-full flex items-center justify-center">
              <div className="text-center space-y-4">
                <Calendar className="h-16 w-16 mx-auto text-muted-foreground" />
                <h2 className="text-2xl font-semibold">Scheduler</h2>
                <p className="text-muted-foreground">Coming Soon</p>
                <p className="text-sm text-muted-foreground max-w-md">
                  Schedule and automate data pipelines, ingestion jobs, and query executions.
                </p>
              </div>
            </div>
          </TabsContent>
        </Tabs>
      </main>
    </div>
  );
}
