/**
 * ECharts tree-shaken setup for minimal bundle size (~120KB)
 * Import only the components we need
 */

import * as echarts from "echarts/core";

// Chart components
import { BarChart, LineChart, PieChart, ScatterChart, GaugeChart, TreemapChart } from "echarts/charts";

// Component imports
import {
  TitleComponent,
  TooltipComponent,
  GridComponent,
  LegendComponent,
  DatasetComponent,
  TransformComponent,
} from "echarts/components";

// Renderer
import { CanvasRenderer } from "echarts/renderers";

// Register the required components
echarts.use([
  // Charts
  BarChart,
  LineChart,
  PieChart,
  ScatterChart,
  GaugeChart,
  TreemapChart,
  // Components
  TitleComponent,
  TooltipComponent,
  GridComponent,
  LegendComponent,
  DatasetComponent,
  TransformComponent,
  // Renderer
  CanvasRenderer,
]);

// Export configured echarts
export { echarts };

// Type exports
export type EChartsOption = echarts.EChartsCoreOption;
export type EChartsInstance = ReturnType<typeof echarts.init>;
