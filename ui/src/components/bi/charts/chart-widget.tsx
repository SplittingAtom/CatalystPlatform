"use client";

import { useState } from "react";
import { Download, Edit, Loader2, MoreVertical, RefreshCw, Trash2 } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { deleteChart, executeChart } from "@/lib/bi-api";
import type { Chart, ChartExecuteResponse, DrillClickEvent } from "@/types/bi";
import { ChartRenderer } from "./chart-renderer";

interface ChartWidgetProps {
  chart: Chart;
  data?: ChartExecuteResponse;
  onEdit: () => void;
  onRefresh: () => void;
  onDrillClick?: (event: DrillClickEvent) => void;
}

export function ChartWidget({ chart, data, onEdit, onRefresh, onDrillClick }: ChartWidgetProps) {
  const [isDeleting, setIsDeleting] = useState(false);
  const [showDeleteDialog, setShowDeleteDialog] = useState(false);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [localData, setLocalData] = useState<ChartExecuteResponse | undefined>(data);

  // Update local data when prop changes
  if (data && data !== localData) {
    setLocalData(data);
  }

  const handleRefresh = async () => {
    setIsRefreshing(true);
    const result = await executeChart(chart.id);
    if (result.data) {
      setLocalData(result.data);
    }
    setIsRefreshing(false);
  };

  const handleDelete = async () => {
    setIsDeleting(true);
    await deleteChart(chart.id);
    setIsDeleting(false);
    setShowDeleteDialog(false);
    onRefresh();
  };

  const handleExportCsv = () => {
    if (!localData?.data) return;

    const { data: chartData, schema } = localData;
    const columns = schema.map((s) => s.name);

    // Build CSV content
    const rows: string[] = [];

    // Header row
    rows.push(columns.map((col) => `"${col}"`).join(","));

    // Data rows
    const rowCount = chartData[columns[0]]?.length || 0;
    for (let i = 0; i < rowCount; i++) {
      const row = columns.map((col) => {
        const value = chartData[col]?.[i];
        if (value === null || value === undefined) return "";
        if (typeof value === "string") return `"${value.replace(/"/g, '""')}"`;
        return String(value);
      });
      rows.push(row.join(","));
    }

    // Create and download blob
    const csvContent = rows.join("\n");
    const blob = new Blob([csvContent], { type: "text/csv;charset=utf-8;" });
    const link = document.createElement("a");
    const url = URL.createObjectURL(blob);
    link.setAttribute("href", url);
    link.setAttribute("download", `${chart.name.replace(/[^a-zA-Z0-9]/g, "_")}.csv`);
    link.style.visibility = "hidden";
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
  };

  // Calculate grid span based on layout config
  const colSpan = chart.layout_config?.w || 6;
  const rowSpan = chart.layout_config?.h || 4;

  return (
    <>
      <Card
        className="overflow-hidden"
        style={{
          gridColumn: `span ${colSpan}`,
          gridRow: `span ${rowSpan}`,
        }}
      >
        <CardHeader className="p-3 pb-0">
          <div className="flex items-center justify-between">
            <CardTitle className="text-sm font-medium truncate">
              {chart.name}
            </CardTitle>
            <div className="flex items-center gap-1">
              <Button
                variant="ghost"
                size="icon"
                className="h-6 w-6"
                onClick={handleRefresh}
                disabled={isRefreshing}
                aria-label="Refresh chart"
              >
                <RefreshCw
                  className={`h-3 w-3 ${isRefreshing ? "animate-spin" : ""}`}
                />
              </Button>
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button variant="ghost" size="icon" className="h-6 w-6" aria-label="Chart options">
                    <MoreVertical className="h-3 w-3" />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end">
                  <DropdownMenuItem onClick={onEdit}>
                    <Edit className="h-4 w-4 mr-2" />
                    Edit
                  </DropdownMenuItem>
                  <DropdownMenuItem
                    onClick={handleExportCsv}
                    disabled={!localData?.data}
                  >
                    <Download className="h-4 w-4 mr-2" />
                    Export CSV
                  </DropdownMenuItem>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem
                    className="text-destructive"
                    onClick={() => setShowDeleteDialog(true)}
                  >
                    <Trash2 className="h-4 w-4 mr-2" />
                    Delete
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            </div>
          </div>
        </CardHeader>
        <CardContent className="p-3 pt-2 h-[calc(100%-44px)]">
          {!localData ? (
            <div className="h-full flex items-center justify-center">
              <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
            </div>
          ) : localData.row_count === 0 ? (
            <div className="h-full flex items-center justify-center text-muted-foreground text-sm">
              No data
            </div>
          ) : (
            <ChartRenderer
              type={chart.chart_type}
              data={localData.data}
              schema={localData.schema}
              config={chart.chart_config}
              drillConfig={chart.drill_down}
              onDrillClick={onDrillClick}
            />
          )}
        </CardContent>
      </Card>

      <AlertDialog open={showDeleteDialog} onOpenChange={setShowDeleteDialog}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete Chart</AlertDialogTitle>
            <AlertDialogDescription>
              Are you sure you want to delete &quot;{chart.name}&quot;? This action cannot be
              undone.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={isDeleting}>Cancel</AlertDialogCancel>
            <AlertDialogAction
              className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
              onClick={handleDelete}
              disabled={isDeleting}
            >
              {isDeleting && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              Delete
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}
