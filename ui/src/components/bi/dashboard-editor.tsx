"use client";

import { useState, useEffect, useCallback } from "react";
import {
  ArrowLeft,
  BarChart3,
  History,
  Loader2,
  MoreVertical,
  Plus,
  RefreshCw,
  Settings,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { getDashboard, listCharts, updateDashboard, executeAllCharts } from "@/lib/bi-api";
import type { Chart, Dashboard, ChartExecuteResponse } from "@/types/bi";
import { ChartBuilderDialog } from "./chart-builder/chart-builder-dialog";
import { DashboardSettingsDialog } from "./dashboard-settings-dialog";
import { VersionHistoryDialog } from "./version-history-dialog";
import { ChartWidget } from "./charts/chart-widget";

interface DashboardEditorProps {
  dashboardId: string;
  onBack: () => void;
}

export function DashboardEditor({ dashboardId, onBack }: DashboardEditorProps) {
  const [dashboard, setDashboard] = useState<Dashboard | null>(null);
  const [charts, setCharts] = useState<Chart[]>([]);
  const [chartData, setChartData] = useState<Record<string, ChartExecuteResponse>>({});
  const [isLoading, setIsLoading] = useState(true);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [isChartBuilderOpen, setIsChartBuilderOpen] = useState(false);
  const [editingChartId, setEditingChartId] = useState<string | null>(null);
  const [isSettingsOpen, setIsSettingsOpen] = useState(false);
  const [isHistoryOpen, setIsHistoryOpen] = useState(false);

  // Load dashboard and charts
  const loadDashboard = useCallback(async () => {
    setIsLoading(true);
    setError(null);

    const [dashboardResult, chartsResult] = await Promise.all([
      getDashboard(dashboardId),
      listCharts(dashboardId),
    ]);

    if (dashboardResult.error) {
      setError(dashboardResult.error);
    } else if (dashboardResult.data) {
      setDashboard(dashboardResult.data);
    }

    if (chartsResult.data) {
      setCharts(chartsResult.data);
    }

    setIsLoading(false);
  }, [dashboardId]);

  // Execute all charts
  const executeCharts = useCallback(async () => {
    if (charts.length === 0) return;

    setIsRefreshing(true);

    const result = await executeAllCharts(dashboardId);
    if (result.data) {
      setChartData(result.data.results);
    }

    setIsRefreshing(false);
  }, [dashboardId, charts.length]);

  useEffect(() => {
    loadDashboard();
  }, [loadDashboard]);

  // Execute charts when they change
  useEffect(() => {
    if (charts.length > 0) {
      executeCharts();
    }
  }, [charts, executeCharts]);

  // Handle chart creation/update
  const handleChartSaved = () => {
    setIsChartBuilderOpen(false);
    setEditingChartId(null);
    loadDashboard();
  };

  // Handle chart edit
  const handleEditChart = (chartId: string) => {
    setEditingChartId(chartId);
    setIsChartBuilderOpen(true);
  };

  // Handle settings save
  const handleSettingsSaved = () => {
    setIsSettingsOpen(false);
    loadDashboard();
  };

  // Handle version restore
  const handleVersionRestored = () => {
    setIsHistoryOpen(false);
    loadDashboard();
  };

  if (isLoading) {
    return (
      <div className="h-full flex items-center justify-center">
        <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
      </div>
    );
  }

  if (error || !dashboard) {
    return (
      <div className="h-full flex flex-col items-center justify-center gap-4">
        <p className="text-destructive">{error || "Dashboard not found"}</p>
        <Button variant="outline" onClick={onBack}>
          <ArrowLeft className="h-4 w-4 mr-2" />
          Back to Dashboards
        </Button>
      </div>
    );
  }

  return (
    <div className="h-full flex flex-col">
      {/* Header */}
      <div className="flex items-center justify-between mb-4">
        <div className="flex items-center gap-4">
          <Button variant="ghost" size="icon" onClick={onBack} aria-label="Back to dashboards">
            <ArrowLeft className="h-4 w-4" />
          </Button>
          <div>
            <h2 className="text-lg font-semibold">{dashboard.name}</h2>
            {dashboard.description && (
              <p className="text-sm text-muted-foreground">{dashboard.description}</p>
            )}
          </div>
        </div>

        <div className="flex items-center gap-2">
          <Button variant="outline" size="sm" onClick={executeCharts} disabled={isRefreshing}>
            <RefreshCw className={`h-4 w-4 mr-2 ${isRefreshing ? "animate-spin" : ""}`} />
            Refresh
          </Button>
          <Button size="sm" onClick={() => setIsChartBuilderOpen(true)}>
            <Plus className="h-4 w-4 mr-2" />
            Add Chart
          </Button>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon" aria-label="Dashboard options">
                <MoreVertical className="h-4 w-4" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onClick={() => setIsSettingsOpen(true)}>
                <Settings className="h-4 w-4 mr-2" />
                Settings
              </DropdownMenuItem>
              <DropdownMenuItem onClick={() => setIsHistoryOpen(true)}>
                <History className="h-4 w-4 mr-2" />
                Version History
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </div>

      {/* Chart Grid */}
      <div className="flex-1 overflow-auto">
        {charts.length === 0 ? (
          <div className="h-full flex flex-col items-center justify-center gap-4">
            <BarChart3 className="h-16 w-16 text-muted-foreground" />
            <p className="text-muted-foreground">No charts yet</p>
            <Button onClick={() => setIsChartBuilderOpen(true)}>
              <Plus className="h-4 w-4 mr-2" />
              Add Your First Chart
            </Button>
          </div>
        ) : (
          <div className="grid grid-cols-12 gap-4 auto-rows-[80px]">
            {charts.map((chart) => (
              <ChartWidget
                key={chart.id}
                chart={chart}
                data={chartData[chart.id]}
                onEdit={() => handleEditChart(chart.id)}
                onRefresh={loadDashboard}
              />
            ))}
          </div>
        )}
      </div>

      {/* Chart Builder Dialog */}
      <ChartBuilderDialog
        open={isChartBuilderOpen}
        onOpenChange={(open) => {
          setIsChartBuilderOpen(open);
          if (!open) setEditingChartId(null);
        }}
        dashboardId={dashboardId}
        chartId={editingChartId}
        onSaved={handleChartSaved}
      />

      {/* Settings Dialog */}
      <DashboardSettingsDialog
        open={isSettingsOpen}
        onOpenChange={setIsSettingsOpen}
        dashboard={dashboard}
        onSaved={handleSettingsSaved}
      />

      {/* Version History Dialog */}
      <VersionHistoryDialog
        open={isHistoryOpen}
        onOpenChange={setIsHistoryOpen}
        dashboardId={dashboardId}
        onRestored={handleVersionRestored}
      />
    </div>
  );
}
