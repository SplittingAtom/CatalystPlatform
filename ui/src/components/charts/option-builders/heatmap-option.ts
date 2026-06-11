/**
 * Heatmap chart option builder
 */

import type { EChartsOption } from "@/lib/echarts";
import type { ChartConfig } from "@/types/charts";
import type { ChartData } from "./index";

export function buildHeatmapOption(
  chartData: ChartData,
  config: ChartConfig,
  themeOptions: Partial<EChartsOption>
): EChartsOption {
  const { data } = chartData;
  const columns = Object.keys(data);

  if (columns.length < 3) {
    return {};
  }

  // Determine fields
  const xField = config.x_category_field || config.x_axis?.field || columns[0];
  const yField = config.y_category_field || config.y_axis?.field || columns[1];
  const valueField = config.heat_value_field || config.series?.[0]?.field || columns[2];

  const xValues = data[xField] as unknown[];
  const yValues = data[yField] as unknown[];
  const values = data[valueField] as number[];

  // Get unique categories
  const xCategories = [...new Set(xValues.map(String))];
  const yCategories = [...new Set(yValues.map(String))];

  // Build heatmap data as [xIndex, yIndex, value]
  const heatmapData: Array<[number, number, number]> = [];
  const minValue = Math.min(...values.filter((v) => v !== null && v !== undefined));
  const maxValue = Math.max(...values.filter((v) => v !== null && v !== undefined));

  xValues.forEach((x, i) => {
    const xIdx = xCategories.indexOf(String(x));
    const yIdx = yCategories.indexOf(String(yValues[i]));
    const val = values[i];
    if (xIdx >= 0 && yIdx >= 0 && val !== null && val !== undefined) {
      heatmapData.push([xIdx, yIdx, val]);
    }
  });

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
      position: "top",
      formatter: (params: unknown) => {
        const p = params as { data: [number, number, number] };
        const xCat = xCategories[p.data[0]];
        const yCat = yCategories[p.data[1]];
        return `${xField}: ${xCat}<br/>${yField}: ${yCat}<br/>${valueField}: ${p.data[2]}`;
      },
    },
    grid: {
      ...(themeOptions.grid as object || {}),
      top: config.title ? "15%" : "10%",
      bottom: "15%",
    },
    xAxis: {
      type: "category",
      data: xCategories,
      splitArea: { show: true },
      ...(themeOptions.xAxis as object),
    },
    yAxis: {
      type: "category",
      data: yCategories,
      splitArea: { show: true },
      ...(themeOptions.yAxis as object),
    },
    visualMap: {
      min: minValue,
      max: maxValue,
      calculable: true,
      orient: "horizontal",
      left: "center",
      bottom: "0%",
    },
    series: [
      {
        name: valueField,
        type: "heatmap",
        data: heatmapData,
        label: {
          show: config.show_labels,
        },
        emphasis: {
          itemStyle: {
            shadowBlur: 10,
            shadowColor: "rgba(0, 0, 0, 0.5)",
          },
        },
      },
    ],
  };
}
