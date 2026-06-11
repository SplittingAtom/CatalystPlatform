/**
 * Waterfall chart option builder
 * Implemented using stacked bar chart with transparent "placeholder" bars
 */

import type { EChartsOption } from "@/lib/echarts";
import type { ChartConfig } from "@/types/charts";
import type { ChartData } from "./index";

export function buildWaterfallOption(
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
  const categoryField = config.x_axis?.field || columns[0];
  const valueField = config.y_axis?.field || config.series?.[0]?.field || columns[1];

  const categories = data[categoryField] as unknown[];
  const values = data[valueField] as number[];

  // Calculate waterfall data
  const placeholderData: Array<number | string> = [];
  const positiveData: Array<number | string> = [];
  const negativeData: Array<number | string> = [];

  let runningTotal = 0;

  values.forEach((val, idx) => {
    const isLastItem = idx === values.length - 1;

    // Check if this is a "total" row (last item or explicit in config)
    if (isLastItem && Math.abs(val - runningTotal) < 0.01) {
      // This is a total bar
      placeholderData.push(0);
      positiveData.push(val);
      negativeData.push("-");
    } else if (val >= 0) {
      placeholderData.push(runningTotal);
      positiveData.push(val);
      negativeData.push("-");
      runningTotal += val;
    } else {
      placeholderData.push(runningTotal + val);
      positiveData.push("-");
      negativeData.push(Math.abs(val));
      runningTotal += val;
    }
  });

  const positiveColor = config.positive_color || "#91cc75";
  const negativeColor = config.negative_color || "#ee6666";
  const totalColor = config.total_color || "#5470c6";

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
      axisPointer: { type: "shadow" },
      formatter: (params: unknown) => {
        const p = params as Array<{ name: string; value: number | string; seriesName: string }>;
        const item = p.find((i) => i.value !== "-" && i.seriesName !== "Placeholder");
        if (!item) return "";
        return `${item.name}: ${item.value}`;
      },
    },
    legend: {
      show: false,
    },
    grid: {
      ...(themeOptions.grid as object || {}),
      bottom: "10%",
    },
    xAxis: {
      type: "category",
      data: categories as string[],
      ...(themeOptions.xAxis as object),
      axisLabel: {
        ...(themeOptions.xAxis as { axisLabel?: object })?.axisLabel,
        rotate: categories.length > 8 ? 45 : 0,
      },
    },
    yAxis: {
      type: "value",
      ...(themeOptions.yAxis as object),
    },
    series: [
      {
        name: "Placeholder",
        type: "bar",
        stack: "waterfall",
        itemStyle: {
          borderColor: "transparent",
          color: "transparent",
        },
        emphasis: {
          itemStyle: {
            borderColor: "transparent",
            color: "transparent",
          },
        },
        data: placeholderData,
      },
      {
        name: "Positive",
        type: "bar",
        stack: "waterfall",
        itemStyle: {
          color: positiveColor,
        },
        label: {
          show: config.show_labels,
          position: "top",
          formatter: (params: unknown) => {
            const p = params as { value: number | string };
            return p.value === "-" ? "" : String(p.value);
          },
        },
        data: positiveData,
      },
      {
        name: "Negative",
        type: "bar",
        stack: "waterfall",
        itemStyle: {
          color: negativeColor,
        },
        label: {
          show: config.show_labels,
          position: "bottom",
          formatter: (params: unknown) => {
            const p = params as { value: number | string };
            return p.value === "-" ? "" : `-${p.value}`;
          },
        },
        data: negativeData,
      },
    ],
  };
}
