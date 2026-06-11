/**
 * Line/Area chart option builder
 */

import type { EChartsOption } from "@/lib/echarts";
import type { ChartConfig } from "@/types/charts";
import type { ChartData } from "./index";

export function buildLineOption(
  chartData: ChartData,
  config: ChartConfig,
  themeOptions: Partial<EChartsOption>,
  isArea: boolean = false
): EChartsOption {
  const { data, schema } = chartData;
  const columns = Object.keys(data);

  if (columns.length === 0) {
    return {};
  }

  // Determine x-axis and y-axis columns
  const xField = config.x_axis?.field || columns[0];

  // Y-axis fields: use series if defined, otherwise use y_axis.field, or fallback to remaining columns
  let yFields: string[];
  if (config.series && config.series.length > 0) {
    yFields = config.series.map((s) => s.field);
  } else if (config.y_axis?.field) {
    yFields = [config.y_axis.field];
  } else {
    yFields = columns.filter((c) => c !== xField);
  }

  // Get x-axis data
  const xData = (data[xField] ?? []) as unknown[];

  // Build series
  const series = yFields.map((field) => ({
    name: field,
    type: "line" as const,
    data: data[field] as number[],
    smooth: config.smooth,
    stack: config.stacked ? "total" : undefined,
    areaStyle: isArea || config.stacked ? {} : undefined,
    label: {
      show: config.show_labels,
      position: "top" as const,
    },
    emphasis: {
      focus: "series" as const,
    },
  }));

  return {
    ...themeOptions,
    title: config.title
      ? {
          text: config.title,
          subtext: config.subtitle,
          left: "center",
        }
      : undefined,
    tooltip: {
      ...(themeOptions.tooltip as object || {}),
      trigger: "axis",
    },
    legend: config.show_legend !== false
      ? {
          ...(themeOptions.legend as object || {}),
          data: yFields,
          bottom: 0,
        }
      : undefined,
    grid: {
      ...(themeOptions.grid as object || {}),
      bottom: config.show_legend !== false ? "15%" : "10%",
    },
    xAxis: {
      type: "category",
      boundaryGap: false,
      data: xData as string[],
      ...(themeOptions.xAxis as object),
      axisLabel: {
        ...(themeOptions.xAxis as { axisLabel?: object })?.axisLabel,
        rotate: xData.length > 10 ? 45 : 0,
      },
    },
    yAxis: {
      type: "value",
      ...(themeOptions.yAxis as object),
      name: config.y_axis?.label,
    },
    series,
    color: config.colors || (themeOptions.color as string[]),
  };
}
