/**
 * Boxplot chart option builder
 */

import type { EChartsOption } from "@/lib/echarts";
import type { ChartConfig } from "@/types/charts";
import type { ChartData } from "./index";

/**
 * Calculate boxplot statistics from an array of values
 */
function calculateBoxplotStats(values: number[]): [number, number, number, number, number] {
  const sorted = [...values].filter((v) => v !== null && v !== undefined).sort((a, b) => a - b);
  const n = sorted.length;

  if (n === 0) return [0, 0, 0, 0, 0];

  const q1Idx = Math.floor(n * 0.25);
  const q2Idx = Math.floor(n * 0.5);
  const q3Idx = Math.floor(n * 0.75);

  const min = sorted[0];
  const q1 = sorted[q1Idx];
  const median = sorted[q2Idx];
  const q3 = sorted[q3Idx];
  const max = sorted[n - 1];

  return [min, q1, median, q3, max];
}

export function buildBoxplotOption(
  chartData: ChartData,
  config: ChartConfig,
  themeOptions: Partial<EChartsOption>
): EChartsOption {
  const { data } = chartData;
  const columns = Object.keys(data);

  if (columns.length < 2) {
    return {};
  }

  // Determine fields
  const categoryField = config.category_field || config.x_axis?.field || columns[0];
  const valueField = config.values_field || config.y_axis?.field || config.series?.[0]?.field || columns[1];

  const categories = data[categoryField] as unknown[];
  const values = data[valueField] as number[];

  // Group values by category
  const categoryGroups: Record<string, number[]> = {};
  categories.forEach((cat, i) => {
    const key = String(cat);
    if (!categoryGroups[key]) {
      categoryGroups[key] = [];
    }
    if (values[i] !== null && values[i] !== undefined) {
      categoryGroups[key].push(values[i]);
    }
  });

  const uniqueCategories = Object.keys(categoryGroups);

  // Calculate boxplot data for each category
  const boxplotData = uniqueCategories.map((cat) =>
    calculateBoxplotStats(categoryGroups[cat])
  );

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
        const p = params as { name: string; data: [number, number, number, number, number] };
        const [min, q1, median, q3, max] = p.data;
        return `${p.name}<br/>
          Max: ${max}<br/>
          Q3: ${q3}<br/>
          Median: ${median}<br/>
          Q1: ${q1}<br/>
          Min: ${min}`;
      },
    },
    grid: {
      ...(themeOptions.grid as object || {}),
      bottom: "15%",
    },
    xAxis: {
      type: "category",
      data: uniqueCategories,
      ...(themeOptions.xAxis as object),
      boundaryGap: true,
      axisLabel: {
        ...(themeOptions.xAxis as { axisLabel?: object })?.axisLabel,
        rotate: uniqueCategories.length > 8 ? 45 : 0,
      },
    },
    yAxis: {
      type: "value",
      ...(themeOptions.yAxis as object),
      name: config.y_axis?.label || valueField,
    },
    series: [
      {
        name: valueField,
        type: "boxplot",
        data: boxplotData,
        itemStyle: {
          borderWidth: 2,
        },
        emphasis: {
          itemStyle: {
            borderWidth: 3,
          },
        },
      },
    ],
    color: config.colors || (themeOptions.color as string[]),
  };
}
