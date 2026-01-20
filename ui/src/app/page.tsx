"use client";

import { useState, useEffect } from "react";
import { BarChart3, BookOpen, Calendar, Database, FileText, HardDrive, Search, Upload, Wand2 } from "lucide-react";
import { AppMenu } from "@/components/app-menu";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ThemeToggle } from "@/components/theme-toggle";
import { CatalogTab } from "@/components/catalog/catalog-tab";
import { IngestionTab } from "@/components/ingestion/ingestion-tab";
import { WranglingTab } from "@/components/wrangling/wrangling-tab";
import { QueryTab } from "@/components/query/query-tab";
import { LogsTab } from "@/components/logs/logs-tab";
import { BiTab } from "@/components/bi/bi-tab";
import { NotebookTab } from "@/components/notebook/notebook-tab";
import { getHealth, getStorage, StorageInfo } from "@/lib/api";

const STORAGE_KEY = "catalyst-active-tab";
const VALID_TABS = ["catalog", "ingestion", "wrangling", "query", "bi", "notebook", "logs", "scheduler"];

export default function Home() {
  const [apiStatus, setApiStatus] = useState<"checking" | "online" | "offline">(
    "checking"
  );
  const [activeTab, setActiveTab] = useState<string>("catalog");
  const [storageInfo, setStorageInfo] = useState<StorageInfo | null>(null);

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

  // Fetch storage info periodically
  useEffect(() => {
    const fetchStorage = async () => {
      const result = await getStorage();
      if (result.data) {
        setStorageInfo(result.data);
      }
    };
    fetchStorage();
    const interval = setInterval(fetchStorage, 60000); // Update every minute
    return () => clearInterval(interval);
  }, []);

  return (
    <Tabs value={activeTab} onValueChange={handleTabChange} className="h-screen flex flex-col bg-background">
      {/* Header */}
      <header className="border-b flex-shrink-0">
        <div className="px-4 py-2 flex items-center justify-between">
          {/* Left: App Menu + Workload Tabs */}
          <div className="flex items-center gap-4">
            <AppMenu />
            <TabsList className="grid w-fit grid-cols-6">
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
              <TabsTrigger value="bi" className="flex items-center gap-2">
                <BarChart3 className="h-4 w-4" />
                BI
              </TabsTrigger>
              <TabsTrigger value="notebook" className="flex items-center gap-2">
                <BookOpen className="h-4 w-4" />
                Notebook
              </TabsTrigger>
            </TabsList>
          </div>

          {/* Right: System Tabs + API Status + Theme Toggle */}
          <div className="flex items-center gap-2">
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
            <div className="bg-muted inline-flex h-9 items-center justify-center rounded-lg px-3 gap-2 text-sm">
              <HardDrive className="h-4 w-4 text-muted-foreground" />
              <span className="text-muted-foreground font-medium">
                {storageInfo ? storageInfo.size.formatted : "..."}
              </span>
            </div>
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
            <div className="bg-muted inline-flex h-9 items-center justify-center rounded-lg p-[3px]">
              <ThemeToggle />
            </div>
          </div>
        </div>
      </header>

      {/* Main Content */}
      <main className="px-4 py-4 flex-1 overflow-hidden">
        <TabsContent value="catalog" className="h-full overflow-hidden mt-0">
          <CatalogTab />
        </TabsContent>

        <TabsContent value="ingestion" className="h-full overflow-hidden mt-0">
          <IngestionTab />
        </TabsContent>

        <TabsContent value="wrangling" className="h-full overflow-hidden mt-0">
          <WranglingTab />
        </TabsContent>

        <TabsContent value="query" className="h-full overflow-hidden mt-0">
          <QueryTab />
        </TabsContent>

        <TabsContent value="bi" className="h-full overflow-hidden mt-0">
          <BiTab />
        </TabsContent>

        <TabsContent value="notebook" className="h-full overflow-hidden mt-0">
          <NotebookTab />
        </TabsContent>

        <TabsContent value="logs" className="h-full overflow-hidden mt-0">
          <LogsTab />
        </TabsContent>

        <TabsContent value="scheduler" className="h-full overflow-hidden mt-0">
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
      </main>
    </Tabs>
  );
}
