"use client";

import { BarChart3, Loader2 } from "lucide-react";
import { Section } from "./shared";
import {
  BarLineConfig,
  PieConfig,
  HeatmapConfig,
  FunnelConfig,
  RadarConfig,
  BoxplotConfig,
  SankeyConfig,
  SunburstConfig,
  CandlestickConfig,
  ParallelConfig,
  CalendarConfig,
  GaugeConfig,
  KpiConfig,
  TreemapConfig,
  TableConfig,
} from "./chart-configs";
import type { ChartConfig, ChartSchemaResponse } from "@/types/bi";

interface DataMappingSectionProps {
  chartType: string;
  schema: ChartSchemaResponse | null;
  isLoadingSchema: boolean;
  hasDataSource: boolean;
  localConfig: Partial<ChartConfig>;
  updateConfig: (key: keyof ChartConfig, value: unknown) => void;
  updateAxisConfig: (axis: "x_axis" | "y_axis", field: string, value: string) => void;
}

export function DataMappingSection({
  chartType,
  schema,
  isLoadingSchema,
  hasDataSource,
  localConfig,
  updateConfig,
  updateAxisConfig,
}: DataMappingSectionProps) {
  const commonProps = schema
    ? { schema, localConfig, updateConfig, updateAxisConfig }
    : null;

  return (
    <Section title="Data Mapping" icon={BarChart3}>
      {isLoadingSchema ? (
        <div className="flex items-center justify-center py-4">
          <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
        </div>
      ) : schema && commonProps ? (
        <div className="space-y-4">
          {["bar", "line", "area", "scatter", "waterfall"].includes(chartType) && (
            <BarLineConfig {...commonProps} chartType={chartType} />
          )}

          {["pie", "donut"].includes(chartType) && (
            <PieConfig {...commonProps} />
          )}

          {chartType === "heatmap" && (
            <HeatmapConfig {...commonProps} />
          )}

          {chartType === "funnel" && (
            <FunnelConfig {...commonProps} />
          )}

          {chartType === "radar" && (
            <RadarConfig {...commonProps} />
          )}

          {chartType === "boxplot" && (
            <BoxplotConfig {...commonProps} />
          )}

          {chartType === "sankey" && (
            <SankeyConfig {...commonProps} />
          )}

          {chartType === "sunburst" && (
            <SunburstConfig {...commonProps} />
          )}

          {chartType === "candlestick" && (
            <CandlestickConfig {...commonProps} />
          )}

          {chartType === "parallel" && (
            <ParallelConfig {...commonProps} />
          )}

          {chartType === "calendar" && (
            <CalendarConfig {...commonProps} />
          )}

          {chartType === "gauge" && (
            <GaugeConfig {...commonProps} />
          )}

          {chartType === "kpi" && (
            <KpiConfig {...commonProps} />
          )}

          {chartType === "treemap" && (
            <TreemapConfig {...commonProps} />
          )}

          {chartType === "table" && (
            <TableConfig />
          )}
        </div>
      ) : !hasDataSource ? (
        <p className="text-sm text-muted-foreground">
          Configure a data source above to see field mapping options.
        </p>
      ) : (
        <p className="text-sm text-muted-foreground">Unable to load schema</p>
      )}
    </Section>
  );
}
