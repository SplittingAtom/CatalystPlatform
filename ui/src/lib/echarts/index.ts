/**
 * ECharts tree-shaken setup for minimal bundle size
 * Import only the components we need
 */

import * as echarts from "echarts/core";

// Chart components - Basic
import {
  BarChart,
  LineChart,
  PieChart,
  ScatterChart,
  GaugeChart,
  TreemapChart,
  TreeChart,
} from "echarts/charts";

// Chart components - Statistical
import {
  HeatmapChart,
  FunnelChart,
  RadarChart,
  BoxplotChart,
} from "echarts/charts";

// Chart components - Advanced
import {
  SankeyChart,
  SunburstChart,
  CandlestickChart,
  ParallelChart,
} from "echarts/charts";

// Component imports
import {
  TitleComponent,
  TooltipComponent,
  GridComponent,
  LegendComponent,
  DatasetComponent,
  TransformComponent,
  VisualMapComponent,
  CalendarComponent,
  ParallelComponent,
  DataZoomComponent,
  RadarComponent,
} from "echarts/components";

// Renderer
import { CanvasRenderer } from "echarts/renderers";

// Register the required components
echarts.use([
  // Charts - Basic
  BarChart,
  LineChart,
  PieChart,
  ScatterChart,
  GaugeChart,
  TreemapChart,
  TreeChart,
  // Charts - Statistical
  HeatmapChart,
  FunnelChart,
  RadarChart,
  BoxplotChart,
  // Charts - Advanced
  SankeyChart,
  SunburstChart,
  CandlestickChart,
  ParallelChart,
  // Components
  TitleComponent,
  TooltipComponent,
  GridComponent,
  LegendComponent,
  DatasetComponent,
  TransformComponent,
  VisualMapComponent,
  CalendarComponent,
  ParallelComponent,
  DataZoomComponent,
  RadarComponent,
  // Renderer
  CanvasRenderer,
]);

// Export configured echarts
export { echarts };

// Type exports
export type EChartsOption = echarts.EChartsCoreOption;
export type EChartsInstance = ReturnType<typeof echarts.init>;
