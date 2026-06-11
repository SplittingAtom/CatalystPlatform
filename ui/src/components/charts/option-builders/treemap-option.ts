/**
 * Treemap chart option builder
 */

import type { EChartsOption } from "@/lib/echarts";
import type { ChartConfig } from "@/types/charts";
import type { ChartData } from "./index";

export function buildTreemapOption(
  chartData: ChartData,
  config: ChartConfig,
  themeOptions: Partial<EChartsOption>
): EChartsOption {
  const { data, schema } = chartData;
  const columns = Object.keys(data);

  if (columns.length < 2) {
    return {};
  }

  // First column is name, second is value
  const nameField = config.x_axis?.field || columns[0];
  const valueField = config.y_axis?.field || config.series?.[0]?.field || columns[1];

  const names = data[nameField] as string[];
  const values = data[valueField] as number[];

  // Build treemap data
  const treemapData = names.map((name, i) => ({
    name,
    value: values[i],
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
      trigger: "item",
      formatter: "{b}: {c}",
    },
    series: [
      {
        type: "treemap",
        data: treemapData,
        roam: false,
        nodeClick: false,
        width: "100%",
        height: "100%",
        top: config.title ? "15%" : "5%",
        left: "5%",
        right: "5%",
        bottom: "5%",
        breadcrumb: {
          show: false,
        },
        label: {
          show: true,
          formatter: "{b}",
          fontSize: 12,
        },
        itemStyle: {
          borderColor: "#fff",
          borderWidth: 1,
          gapWidth: 1,
        },
        levels: [
          {
            itemStyle: {
              borderColor: "#777",
              borderWidth: 0,
              gapWidth: 1,
            },
          },
        ],
      },
    ],
    color: config.colors || (themeOptions.color as string[]),
  };
}
