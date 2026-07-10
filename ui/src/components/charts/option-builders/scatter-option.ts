/**
 * Scatter chart option builder
 */

import type { EChartsOption } from "@/lib/echarts";
import type { ChartConfig } from "@/types/charts";
import type { ChartData } from "./index";

export function buildScatterOption(
  chartData: ChartData,
  config: ChartConfig,
  themeOptions: Partial<EChartsOption>
): EChartsOption {
  const { data, schema } = chartData;
  const columns = Object.keys(data);

  if (columns.length < 2) {
    return {};
  }

  // First two columns are x and y
  const xField = config.x_axis?.field || columns[0];
  const yField = config.y_axis?.field || config.series?.[0]?.field || columns[1];

  const xValues = data[xField] as number[];
  const yValues = data[yField] as number[];

  // Build scatter data as [x, y] pairs
  const scatterData = xValues.map((x, i) => [x, yValues[i]]);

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
      trigger: "item",
      formatter: (params: unknown) => {
        const p = params as { data: [number, number] };
        return `${xField}: ${p.data[0]}<br/>${yField}: ${p.data[1]}`;
      },
    },
    legend: config.show_legend !== false
      ? {
          ...(themeOptions.legend as object || {}),
          bottom: 0,
        }
      : undefined,
    grid: {
      ...(themeOptions.grid as object || {}),
    },
    xAxis: {
      type: "value",
      ...(themeOptions.xAxis as object),
      name: config.x_axis?.label || xField,
    },
    yAxis: {
      type: "value",
      ...(themeOptions.yAxis as object),
      name: config.y_axis?.label || yField,
    },
    series: [
      {
        name: yField,
        type: "scatter",
        data: scatterData,
        symbolSize: 8,
        emphasis: {
          focus: "self",
        },
        label: {
          show: config.show_labels,
          formatter: (params: unknown) => {
            const p = params as { data: [number, number] };
            return String(p.data[1]);
          },
          position: "top",
        },
      },
    ],
    color: config.colors || (themeOptions.color as string[]),
  };
}
