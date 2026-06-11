/**
 * Pie/Donut chart option builder
 */

import type { EChartsOption } from "@/lib/echarts";
import type { ChartConfig } from "@/types/charts";
import type { ChartData } from "./index";

export function buildPieOption(
  chartData: ChartData,
  config: ChartConfig,
  themeOptions: Partial<EChartsOption>,
  isDonut: boolean = false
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

  // Build pie data
  const pieData = names.map((name, i) => ({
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
      formatter: "{a} <br/>{b}: {c} ({d}%)",
    },
    legend: config.show_legend !== false
      ? {
          ...(themeOptions.legend as object || {}),
          orient: "horizontal" as const,
          bottom: 0,
          data: names,
        }
      : undefined,
    series: [
      {
        name: valueField,
        type: "pie",
        radius: isDonut ? ["40%", "70%"] : "70%",
        center: ["50%", "45%"],
        avoidLabelOverlap: true,
        itemStyle: {
          borderRadius: isDonut ? 8 : 0,
          borderColor: "transparent",
          borderWidth: 2,
        },
        label: {
          show: config.show_labels,
          formatter: "{b}: {d}%",
        },
        labelLine: {
          show: config.show_labels,
        },
        emphasis: {
          label: {
            show: true,
            fontSize: 14,
            fontWeight: "bold",
          },
        },
        data: pieData,
      },
    ],
    color: config.colors || (themeOptions.color as string[]),
  };
}
