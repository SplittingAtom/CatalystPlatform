"use client";

import { useState, useEffect, useCallback } from "react";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ReactorList } from "./reactor-list";
import { ReactorHealthCard } from "./reactor-health-card";
import { WorkloadList } from "./workload-list";
import {
  RefreshCw,
  Loader2,
  Server,
  Package,
  Settings,
} from "lucide-react";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  listReactors,
  listWorkloads,
  getReactorHealth,
  drainReactor,
  deregisterReactor,
  dispatchWorkload,
  cancelWorkload,
  retryWorkload,
  checkWorkloadTimeouts,
  markUnhealthyReactors,
  dispatchPendingWorkloads,
} from "@/lib/reactor-api";
import type {
  ReactorSummary,
  ReactorHealth,
  ReactorListResponse,
  WorkloadSummary,
  WorkloadListFilters,
} from "@/types/reactor";

type SubTab = "reactors" | "workloads";

export function ReactorsTab() {
  const [subTab, setSubTab] = useState<SubTab>("reactors");
  const [reactors, setReactors] = useState<ReactorSummary[]>([]);
  const [reactorListData, setReactorListData] = useState<ReactorListResponse | null>(null);
  const [health, setHealth] = useState<ReactorHealth | null>(null);
  const [workloads, setWorkloads] = useState<WorkloadSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [workloadFilters, setWorkloadFilters] = useState<Partial<WorkloadListFilters>>({
    page: 1,
    limit: 50,
  });

  const loadReactors = useCallback(async () => {
    const [reactorResult, healthResult] = await Promise.all([
      listReactors(),
      getReactorHealth(),
    ]);

    if (reactorResult.data) {
      setReactors(reactorResult.data.reactors);
      setReactorListData(reactorResult.data);
    }
    if (healthResult.data) {
      setHealth(healthResult.data);
    }
  }, []);

  const loadWorkloads = useCallback(async () => {
    const result = await listWorkloads(workloadFilters);
    if (result.data) {
      setWorkloads(result.data.workloads);
    }
  }, [workloadFilters]);

  useEffect(() => {
    const load = async () => {
      setLoading(true);
      await Promise.all([loadReactors(), loadWorkloads()]);
      setLoading(false);
    };
    load();
  }, [loadReactors, loadWorkloads]);

  // Auto-refresh every 10 seconds
  useEffect(() => {
    const interval = setInterval(() => {
      Promise.all([loadReactors(), loadWorkloads()]);
    }, 10000);
    return () => clearInterval(interval);
  }, [loadReactors, loadWorkloads]);

  const handleRefresh = async () => {
    setRefreshing(true);
    await Promise.all([loadReactors(), loadWorkloads()]);
    setRefreshing(false);
  };

  const handleDrainReactor = async (reactorId: string) => {
    await drainReactor(reactorId);
    await loadReactors();
  };

  const handleDeregisterReactor = async (reactorId: string) => {
    await deregisterReactor(reactorId);
    await loadReactors();
  };

  const handleDispatchWorkload = async (workloadId: string) => {
    await dispatchWorkload(workloadId);
    await loadWorkloads();
  };

  const handleCancelWorkload = async (workloadId: string) => {
    await cancelWorkload(workloadId);
    await loadWorkloads();
  };

  const handleRetryWorkload = async (workloadId: string) => {
    await retryWorkload(workloadId);
    await loadWorkloads();
  };

  const handleSelectReactor = (reactor: ReactorSummary) => {
    // Future: could open a detail view
    console.log("Selected reactor:", reactor);
  };

  const handleMaintenanceAction = async (action: string) => {
    switch (action) {
      case "check-timeouts":
        await checkWorkloadTimeouts();
        break;
      case "mark-unhealthy":
        await markUnhealthyReactors();
        break;
      case "dispatch-pending":
        await dispatchPendingWorkloads();
        break;
    }
    await Promise.all([loadReactors(), loadWorkloads()]);
  };

  if (loading) {
    return (
      <div className="h-full flex items-center justify-center">
        <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
      </div>
    );
  }

  return (
    <div className="h-full flex flex-col gap-4">
      {/* Health Overview */}
      <ReactorHealthCard health={health} listData={reactorListData} />

      {/* Header */}
      <div className="flex items-center justify-between">
        <h2 className="text-2xl font-semibold">Reactor Management</h2>
        <div className="flex items-center gap-2">
          {/* Maintenance Menu */}
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="outline" size="sm">
                <Settings className="h-4 w-4 mr-2" />
                Maintenance
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onClick={() => handleMaintenanceAction("check-timeouts")}>
                Check Timeouts
              </DropdownMenuItem>
              <DropdownMenuItem onClick={() => handleMaintenanceAction("mark-unhealthy")}>
                Mark Unhealthy Reactors
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem onClick={() => handleMaintenanceAction("dispatch-pending")}>
                Dispatch Pending Workloads
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>

          <Button
            variant="outline"
            size="icon"
            onClick={handleRefresh}
            disabled={refreshing}
          >
            <RefreshCw className={`h-4 w-4 ${refreshing ? "animate-spin" : ""}`} />
          </Button>
        </div>
      </div>

      {/* Sub-tabs: Reactors / Workloads */}
      <Tabs value={subTab} onValueChange={(v) => setSubTab(v as SubTab)} className="flex-1 flex flex-col">
        <TabsList className="w-fit">
          <TabsTrigger value="reactors" className="flex items-center gap-2">
            <Server className="h-4 w-4" />
            Reactors
            {reactors.length > 0 && (
              <span className="ml-1 text-xs bg-muted px-1.5 py-0.5 rounded">
                {reactors.length}
              </span>
            )}
          </TabsTrigger>
          <TabsTrigger value="workloads" className="flex items-center gap-2">
            <Package className="h-4 w-4" />
            Workloads
            {workloads.length > 0 && (
              <span className="ml-1 text-xs bg-muted px-1.5 py-0.5 rounded">
                {workloads.length}
              </span>
            )}
          </TabsTrigger>
        </TabsList>

        <TabsContent value="reactors" className="flex-1 overflow-auto mt-4">
          <ReactorList
            reactors={reactors}
            loading={false}
            onSelectReactor={handleSelectReactor}
            onDrainReactor={handleDrainReactor}
            onDeregisterReactor={handleDeregisterReactor}
          />
        </TabsContent>

        <TabsContent value="workloads" className="flex-1 overflow-auto mt-4">
          <WorkloadList
            workloads={workloads}
            loading={false}
            onDispatchWorkload={handleDispatchWorkload}
            onCancelWorkload={handleCancelWorkload}
            onRetryWorkload={handleRetryWorkload}
          />
        </TabsContent>
      </Tabs>
    </div>
  );
}
