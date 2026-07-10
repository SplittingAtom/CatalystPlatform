/**
 * Funnel chart option builder
 */

import type { EChartsOption } from "@/lib/echarts";
import type { ChartConfig } from "@/types/charts";
import type { ChartData } from "./index";

export function buildFunnelOption(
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
  const nameField = config.name_field || config.x_axis?.field || columns[0];
  const valueField = config.value_field || config.y_axis?.field || config.series?.[0]?.field || columns[1];

  const names = data[nameField] as unknown[];
  const values = data[valueField] as number[];

  // Build funnel data as { name, value } pairs
  const funnelData = names.map((name, i) => ({
    name: String(name),
    value: values[i],
  }));

  // Sort by value descending for proper funnel appearance
  funnelData.sort((a, b) => b.value - a.value);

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
      formatter: "{b}: {c} ({d}%)",
    },
    legend: config.show_legend !== false
      ? {
          ...(themeOptions.legend as object || {}),
          data: funnelData.map((d) => d.name),
          bottom: 0,
        }
      : undefined,
    series: [
      {
        name: valueField,
        type: "funnel",
        left: "10%",
        top: config.title ? 60 : 40,
        bottom: config.show_legend !== false ? 60 : 20,
        width: "80%",
        min: 0,
        max: Math.max(...values),
        minSize: "0%",
        maxSize: "100%",
        sort: "descending",
        gap: 2,
        label: {
          show: config.show_labels !== false,
          position: "inside",
          formatter: "{b}",
        },
        labelLine: {
          length: 10,
          lineStyle: {
            width: 1,
          },
        },
        itemStyle: {
          borderColor: "#fff",
          borderWidth: 1,
        },
        emphasis: {
          label: {
            fontSize: 14,
          },
        },
        data: funnelData,
      },
    ],
    color: config.colors || (themeOptions.color as string[]),
  };
}
