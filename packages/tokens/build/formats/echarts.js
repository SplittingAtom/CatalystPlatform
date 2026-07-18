import { chartSeries, get } from "../lib.js";

/**
 * ECharts theme object, register with `echarts.registerTheme(name, theme)`
 * or spread into option builders. Mirrors the structure of the legacy
 * ui/src/lib/echarts/themes.ts objects.
 */
export function echartsTheme(tokens) {
  const axis = {
    axisLine: { lineStyle: { color: get(tokens, "chart.axis-line") } },
    axisLabel: { color: get(tokens, "chart.axis-label") },
    splitLine: { lineStyle: { color: get(tokens, "chart.split-line") } },
  };
  return {
    animation: true,
    animationDuration: 300,
    color: chartSeries(tokens),
    backgroundColor: "transparent",
    textStyle: { color: get(tokens, "chart.text") },
    title: {
      textStyle: { color: get(tokens, "chart.title") },
      subtextStyle: { color: get(tokens, "chart.subtitle") },
    },
    legend: {
      bottom: 0,
      itemWidth: 14,
      itemHeight: 14,
      textStyle: { color: get(tokens, "chart.text"), fontSize: 12 },
    },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "shadow" },
      backgroundColor: get(tokens, "chart.tooltip-background"),
      borderColor: get(tokens, "chart.tooltip-border"),
      textStyle: { color: get(tokens, "chart.text") },
    },
    grid: { left: "3%", right: "4%", bottom: "15%", top: "10%", containLabel: true },
    xAxis: axis,
    yAxis: axis,
  };
}
