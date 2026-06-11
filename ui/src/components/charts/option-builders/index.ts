/**
 * ECharts option builders for different chart types
 */

import type { EChartsOption } from "@/lib/echarts";
import type { ChartConfig, ChartType } from "@/types/charts";
// Basic charts
import { buildBarOption } from "./bar-option";
import { buildLineOption } from "./line-option";
import { buildPieOption } from "./pie-option";
import { buildScatterOption } from "./scatter-option";
import { buildGaugeOption } from "./gauge-option";
import { buildTreemapOption } from "./treemap-option";
// Statistical charts
import { buildHeatmapOption } from "./heatmap-option";
import { buildFunnelOption } from "./funnel-option";
import { buildRadarOption } from "./radar-option";
import { buildWaterfallOption } from "./waterfall-option";
import { buildBoxplotOption } from "./boxplot-option";
// Advanced charts
import { buildSankeyOption } from "./sankey-option";
import { buildSunburstOption } from "./sunburst-option";
import { buildCandlestickOption } from "./candlestick-option";
import { buildParallelOption } from "./parallel-option";
import { buildCalendarOption } from "./calendar-option";

export interface ChartData {
  data: Record<string, unknown[]>;
  schema: Array<{ name: string; type: string }>;
}

export type OptionBuilder = (
  chartData: ChartData,
  config: ChartConfig,
  themeOptions: Partial<EChartsOption>
) => EChartsOption;

// Registry of option builders
const optionBuilders: Record<ChartType, OptionBuilder> = {
  // Basic charts
  bar: buildBarOption,
  line: buildLineOption,
  area: (data, config, theme) => buildLineOption(data, { ...config, stacked: true }, theme, true),
  pie: buildPieOption,
  donut: (data, config, theme) => buildPieOption(data, config, theme, true),
  scatter: buildScatterOption,
  gauge: buildGaugeOption,
  treemap: buildTreemapOption,
  // KPI and Table are handled separately in ChartRenderer
  kpi: () => ({}),
  table: () => ({}),
  // Statistical charts
  heatmap: buildHeatmapOption,
  funnel: buildFunnelOption,
  radar: buildRadarOption,
  waterfall: buildWaterfallOption,
  boxplot: buildBoxplotOption,
  // Advanced charts
  sankey: buildSankeyOption,
  sunburst: buildSunburstOption,
  candlestick: buildCandlestickOption,
  parallel: buildParallelOption,
  calendar: buildCalendarOption,
};

/**
 * Build ECharts options for a given chart type
 */
export function buildChartOptions(
  type: ChartType,
  chartData: ChartData,
  config: ChartConfig,
  themeOptions: Partial<EChartsOption>
): EChartsOption {
  const builder = optionBuilders[type];
  if (!builder) {
    console.warn(`No option builder for chart type: ${type}`);
    return {};
  }
  return builder(chartData, config, themeOptions);
}

// Re-export individual builders for direct use
// Basic charts
export { buildBarOption } from "./bar-option";
export { buildLineOption } from "./line-option";
export { buildPieOption } from "./pie-option";
export { buildScatterOption } from "./scatter-option";
export { buildGaugeOption } from "./gauge-option";
export { buildTreemapOption } from "./treemap-option";
// Statistical charts
export { buildHeatmapOption } from "./heatmap-option";
export { buildFunnelOption } from "./funnel-option";
export { buildRadarOption } from "./radar-option";
export { buildWaterfallOption } from "./waterfall-option";
export { buildBoxplotOption } from "./boxplot-option";
// Advanced charts
export { buildSankeyOption } from "./sankey-option";
export { buildSunburstOption } from "./sunburst-option";
export { buildCandlestickOption } from "./candlestick-option";
export { buildParallelOption } from "./parallel-option";
export { buildCalendarOption } from "./calendar-option";
