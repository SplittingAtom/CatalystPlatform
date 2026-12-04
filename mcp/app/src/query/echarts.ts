// The one place Lake Query touches ECharts (CAT-296): a tree-shaken build with
// the Catalyst Query tool's chart types and the canvas renderer. Tests replace
// this module, so the rest of the app stays DOM- and canvas-agnostic.
import { BarChart, HeatmapChart, LineChart, PieChart } from "echarts/charts";
import { DataZoomComponent, GridComponent, LegendComponent, TooltipComponent, VisualMapComponent } from "echarts/components";
import { init, use } from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";

use([BarChart, LineChart, PieChart, HeatmapChart, GridComponent, TooltipComponent, LegendComponent, VisualMapComponent, DataZoomComponent, CanvasRenderer]);

export interface ChartHandle {
  setOption(option: object, notMerge?: boolean): void;
  resize(): void;
  dispose(): void;
}

export function createChart(el: HTMLElement): ChartHandle {
  return init(el, undefined, { renderer: "canvas" });
}
