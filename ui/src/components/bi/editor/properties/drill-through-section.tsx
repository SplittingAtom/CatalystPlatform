"use client";

import { useState, useEffect } from "react";
import { MousePointerClick, Filter, LayoutDashboard, ExternalLink, Loader2 } from "lucide-react";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { listDashboards } from "@/lib/bi-api";
import type {
  DrillThroughConfig,
  DrillTargetType,
  ChartSchemaResponse,
  FilterConfig,
  DashboardSummary,
} from "@/types/bi";

interface DrillThroughSectionProps {
  config: DrillThroughConfig | null;
  schema: ChartSchemaResponse | null;
  dashboardFilters: FilterConfig[];
  currentDashboardId: string;
  onChange: (config: DrillThroughConfig | null) => void;
}

const DEFAULT_CONFIG: DrillThroughConfig = {
  enabled: false,
  target_type: "filter",
  open_in_new_tab: true,
};

export function DrillThroughSection({
  config,
  schema,
  dashboardFilters,
  currentDashboardId,
  onChange,
}: DrillThroughSectionProps) {
  const [localConfig, setLocalConfig] = useState<DrillThroughConfig>(
    config || DEFAULT_CONFIG
  );
  const [availableDashboards, setAvailableDashboards] = useState<DashboardSummary[]>([]);
  const [isLoadingDashboards, setIsLoadingDashboards] = useState(false);

  // Load dashboards when target type is "dashboard"
  useEffect(() => {
    if (localConfig.target_type !== "dashboard" || availableDashboards.length > 0) {
      return;
    }

    let cancelled = false;

    const loadDashboards = async () => {
      setIsLoadingDashboards(true);
      const result = await listDashboards({ limit: 100 });
      if (cancelled) return;
      if (result.data) {
        // Filter out current dashboard
        setAvailableDashboards(
          result.data.dashboards.filter((d) => d.id !== currentDashboardId)
        );
      }
      setIsLoadingDashboards(false);
    };

    loadDashboards();

    return () => {
      cancelled = true;
    };
  }, [localConfig.target_type, currentDashboardId, availableDashboards.length]);

  // Sync local config changes to parent
  const updateConfig = (updates: Partial<DrillThroughConfig>) => {
    const newConfig = { ...localConfig, ...updates };
    setLocalConfig(newConfig);
    onChange(newConfig.enabled ? newConfig : null);
  };

  // Get available columns for filter field selection
  const allColumns = [
    ...(schema?.category_columns || []),
    ...(schema?.date_columns || []),
  ];

  return (
    <div className="space-y-4">
      {/* Enable Toggle */}
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <MousePointerClick className="h-4 w-4 text-muted-foreground" />
          <Label className="text-xs">Enable Drill-Through</Label>
        </div>
        <Switch
          checked={localConfig.enabled}
          onCheckedChange={(checked) => updateConfig({ enabled: checked })}
        />
      </div>

      {localConfig.enabled && (
        <>
          {/* Target Type */}
          <div className="space-y-2">
            <Label className="text-xs">Drill Action</Label>
            <Select
              value={localConfig.target_type}
              onValueChange={(value: DrillTargetType) =>
                updateConfig({ target_type: value })
              }
            >
              <SelectTrigger className="h-9">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="filter">
                  <div className="flex items-center gap-2">
                    <Filter className="h-3 w-3" />
                    Apply Filter
                  </div>
                </SelectItem>
                <SelectItem value="dashboard">
                  <div className="flex items-center gap-2">
                    <LayoutDashboard className="h-3 w-3" />
                    Navigate to Dashboard
                  </div>
                </SelectItem>
                <SelectItem value="url">
                  <div className="flex items-center gap-2">
                    <ExternalLink className="h-3 w-3" />
                    Open URL
                  </div>
                </SelectItem>
              </SelectContent>
            </Select>
          </div>

          {/* Filter Target Config */}
          {localConfig.target_type === "filter" && (
            <div className="space-y-2">
              <Label className="text-xs">Filter Field</Label>
              <Select
                value={localConfig.filter_field || ""}
                onValueChange={(value) => updateConfig({ filter_field: value || undefined })}
              >
                <SelectTrigger className="h-9">
                  <SelectValue placeholder="Select filter to apply" />
                </SelectTrigger>
                <SelectContent>
                  {/* Dashboard filters first */}
                  {dashboardFilters.length > 0 && (
                    <>
                      <div className="px-2 py-1.5 text-xs font-medium text-muted-foreground">
                        Dashboard Filters
                      </div>
                      {dashboardFilters.map((filter) => (
                        <SelectItem key={filter.id} value={filter.field}>
                          {filter.label || filter.field}
                        </SelectItem>
                      ))}
                    </>
                  )}
                  {/* Data columns */}
                  {allColumns.length > 0 && (
                    <>
                      <div className="px-2 py-1.5 text-xs font-medium text-muted-foreground">
                        Data Columns
                      </div>
                      {allColumns.map((col) => (
                        <SelectItem key={col} value={col}>
                          {col}
                        </SelectItem>
                      ))}
                    </>
                  )}
                </SelectContent>
              </Select>
              <p className="text-xs text-muted-foreground">
                Clicking chart elements will set this filter to the clicked value
              </p>
            </div>
          )}

          {/* Dashboard Target Config */}
          {localConfig.target_type === "dashboard" && (
            <>
              <div className="space-y-2">
                <Label className="text-xs">Target Dashboard</Label>
                {isLoadingDashboards ? (
                  <div className="flex items-center justify-center py-4">
                    <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
                  </div>
                ) : (
                  <Select
                    value={localConfig.target_dashboard_id || ""}
                    onValueChange={(value) =>
                      updateConfig({ target_dashboard_id: value || undefined })
                    }
                  >
                    <SelectTrigger className="h-9">
                      <SelectValue placeholder="Select dashboard" />
                    </SelectTrigger>
                    <SelectContent>
                      {availableDashboards.map((dashboard) => (
                        <SelectItem key={dashboard.id} value={dashboard.id}>
                          {dashboard.name}
                        </SelectItem>
                      ))}
                      {availableDashboards.length === 0 && (
                        <div className="p-2 text-xs text-muted-foreground text-center">
                          No other dashboards available
                        </div>
                      )}
                    </SelectContent>
                  </Select>
                )}
              </div>

              {/* Parameter mapping hint */}
              <p className="text-xs text-muted-foreground">
                The clicked dimension and value will be passed as URL parameters to the target dashboard
              </p>
            </>
          )}

          {/* URL Target Config */}
          {localConfig.target_type === "url" && (
            <>
              <div className="space-y-2">
                <Label className="text-xs">URL Template</Label>
                <Input
                  value={localConfig.url_template || ""}
                  onChange={(e) => updateConfig({ url_template: e.target.value })}
                  placeholder="https://example.com/detail/{value}"
                  className="h-9 font-mono text-xs"
                />
                <p className="text-xs text-muted-foreground">
                  Use placeholders: {"{value}"}, {"{dimension}"}, {"{seriesName}"}
                </p>
              </div>

              <div className="flex items-center justify-between">
                <Label className="text-xs">Open in New Tab</Label>
                <Switch
                  checked={localConfig.open_in_new_tab ?? true}
                  onCheckedChange={(checked) => updateConfig({ open_in_new_tab: checked })}
                />
              </div>
            </>
          )}
        </>
      )}
    </div>
  );
}
