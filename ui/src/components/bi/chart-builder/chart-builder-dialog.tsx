"use client";

import { useState, useEffect } from "react";
import {
  BarChart3,
  LineChart,
  PieChart,
  Activity,
  Gauge,
  Hash,
  Table,
  Grid3X3,
  Circle,
  AreaChart,
  Loader2,
  Play,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ScrollArea } from "@/components/ui/scroll-area";
import { cn } from "@/lib/utils";
import {
  createChart,
  updateChart,
  getChart,
  previewChart,
} from "@/lib/bi-api";
import type {
  Chart,
  ChartType,
  ChartConfig,
  DataSource,
  SqlDataSource,
  ChartPreviewResponse,
} from "@/types/bi";
import { ChartRenderer } from "../charts/chart-renderer";

interface ChartBuilderDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  dashboardId: string;
  chartId: string | null;
  onSaved: () => void;
}

const CHART_TYPES: { type: ChartType; label: string; icon: React.ElementType }[] = [
  { type: "bar", label: "Bar", icon: BarChart3 },
  { type: "line", label: "Line", icon: LineChart },
  { type: "area", label: "Area", icon: AreaChart },
  { type: "pie", label: "Pie", icon: PieChart },
  { type: "donut", label: "Donut", icon: Circle },
  { type: "scatter", label: "Scatter", icon: Activity },
  { type: "gauge", label: "Gauge", icon: Gauge },
  { type: "kpi", label: "KPI", icon: Hash },
  { type: "treemap", label: "Treemap", icon: Grid3X3 },
  { type: "table", label: "Table", icon: Table },
];

export function ChartBuilderDialog({
  open,
  onOpenChange,
  dashboardId,
  chartId,
  onSaved,
}: ChartBuilderDialogProps) {
  // Form state
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [chartType, setChartType] = useState<ChartType>("bar");
  const [sql, setSql] = useState("SELECT * FROM your_table LIMIT 100");
  const [chartConfig, setChartConfig] = useState<ChartConfig>({});

  // UI state
  const [isLoading, setIsLoading] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const [isPreviewing, setIsPreviewing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [previewData, setPreviewData] = useState<ChartPreviewResponse | null>(null);

  // Load existing chart when editing
  useEffect(() => {
    if (open && chartId) {
      setIsLoading(true);
      getChart(chartId).then((result) => {
        if (result.data) {
          const chart = result.data;
          setName(chart.name);
          setDescription(chart.description || "");
          setChartType(chart.chart_type);
          setChartConfig(chart.chart_config);
          if (chart.data_source.type === "sql") {
            setSql((chart.data_source as SqlDataSource).sql);
          }
        }
        setIsLoading(false);
      });
    } else if (open) {
      // Reset form for new chart
      setName("");
      setDescription("");
      setChartType("bar");
      setSql("SELECT * FROM your_table LIMIT 100");
      setChartConfig({});
      setPreviewData(null);
      setError(null);
    }
  }, [open, chartId]);

  // Handle preview
  const handlePreview = async () => {
    setIsPreviewing(true);
    setError(null);

    const dataSource: DataSource = {
      type: "sql",
      sql: sql,
    };

    const result = await previewChart({
      data_source: dataSource,
      limit: 1000,
    });

    if (result.error) {
      setError(result.error);
      setPreviewData(null);
    } else if (result.data) {
      setPreviewData(result.data);
    }

    setIsPreviewing(false);
  };

  // Handle save
  const handleSave = async () => {
    if (!name.trim()) {
      setError("Chart name is required");
      return;
    }

    if (!sql.trim()) {
      setError("SQL query is required");
      return;
    }

    setIsSaving(true);
    setError(null);

    const dataSource: DataSource = {
      type: "sql",
      sql: sql,
    };

    if (chartId) {
      // Update existing chart
      const result = await updateChart(chartId, {
        name: name.trim(),
        description: description.trim() || undefined,
        chart_type: chartType,
        data_source: dataSource,
        chart_config: chartConfig,
      });

      if (result.error) {
        setError(result.error);
        setIsSaving(false);
        return;
      }
    } else {
      // Create new chart
      const result = await createChart(dashboardId, {
        name: name.trim(),
        description: description.trim() || undefined,
        chart_type: chartType,
        data_source: dataSource,
        chart_config: chartConfig,
      });

      if (result.error) {
        setError(result.error);
        setIsSaving(false);
        return;
      }
    }

    setIsSaving(false);
    onSaved();
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-4xl h-[80vh] flex flex-col">
        <DialogHeader>
          <DialogTitle>{chartId ? "Edit Chart" : "Add Chart"}</DialogTitle>
          <DialogDescription>
            Configure your chart by writing a SQL query and selecting a visualization type.
          </DialogDescription>
        </DialogHeader>

        {isLoading ? (
          <div className="flex-1 flex items-center justify-center">
            <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
          </div>
        ) : (
          <div className="flex-1 overflow-hidden flex gap-4">
            {/* Left side: Configuration */}
            <div className="w-1/2 flex flex-col gap-4 overflow-auto pr-2">
              {/* Name & Description */}
              <div className="grid gap-2">
                <Label htmlFor="chart-name">Name</Label>
                <Input
                  id="chart-name"
                  placeholder="My Chart"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                />
              </div>

              <div className="grid gap-2">
                <Label htmlFor="chart-description">Description (optional)</Label>
                <Input
                  id="chart-description"
                  placeholder="Chart description..."
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                />
              </div>

              {/* Chart Type Selection */}
              <div className="grid gap-2">
                <Label>Chart Type</Label>
                <div className="grid grid-cols-5 gap-2">
                  {CHART_TYPES.map(({ type, label, icon: Icon }) => (
                    <button
                      key={type}
                      type="button"
                      onClick={() => setChartType(type)}
                      className={cn(
                        "flex flex-col items-center gap-1 p-2 rounded-md border transition-colors",
                        chartType === type
                          ? "border-primary bg-primary/5"
                          : "border-muted hover:border-primary/50"
                      )}
                    >
                      <Icon className="h-5 w-5" />
                      <span className="text-xs">{label}</span>
                    </button>
                  ))}
                </div>
              </div>

              {/* SQL Editor */}
              <div className="grid gap-2 flex-1">
                <div className="flex items-center justify-between">
                  <Label htmlFor="chart-sql">SQL Query</Label>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={handlePreview}
                    disabled={isPreviewing || !sql.trim()}
                  >
                    {isPreviewing ? (
                      <Loader2 className="h-4 w-4 mr-2 animate-spin" />
                    ) : (
                      <Play className="h-4 w-4 mr-2" />
                    )}
                    Preview
                  </Button>
                </div>
                <Textarea
                  id="chart-sql"
                  placeholder="SELECT column1, column2 FROM table_name LIMIT 100"
                  value={sql}
                  onChange={(e) => setSql(e.target.value)}
                  className="font-mono text-sm flex-1 min-h-[150px]"
                />
              </div>

              {error && (
                <div className="text-sm text-destructive bg-destructive/10 p-2 rounded">
                  {error}
                </div>
              )}
            </div>

            {/* Right side: Preview */}
            <div className="w-1/2 flex flex-col border rounded-lg overflow-hidden">
              <div className="p-2 border-b bg-muted/50">
                <span className="text-sm font-medium">Preview</span>
                {previewData && (
                  <span className="text-xs text-muted-foreground ml-2">
                    {previewData.row_count} rows
                  </span>
                )}
              </div>
              <div className="flex-1 p-4 overflow-auto">
                {!previewData ? (
                  <div className="h-full flex items-center justify-center text-muted-foreground">
                    Click &quot;Preview&quot; to see your data
                  </div>
                ) : previewData.row_count === 0 ? (
                  <div className="h-full flex items-center justify-center text-muted-foreground">
                    Query returned no results
                  </div>
                ) : (
                  <ChartRenderer
                    type={chartType}
                    data={previewData.data}
                    schema={previewData.schema}
                    config={chartConfig}
                  />
                )}
              </div>
            </div>
          </div>
        )}

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={handleSave} disabled={isSaving || !name.trim() || !sql.trim()}>
            {isSaving && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            {chartId ? "Save Changes" : "Add Chart"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
