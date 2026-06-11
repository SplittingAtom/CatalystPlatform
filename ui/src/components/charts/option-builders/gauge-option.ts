/**
 * Gauge chart option builder
 */

import type { EChartsOption } from "@/lib/echarts";
import type { ChartConfig } from "@/types/charts";
import type { ChartData } from "./index";

export function buildGaugeOption(
  chartData: ChartData,
  config: ChartConfig,
  themeOptions: Partial<EChartsOption>
): EChartsOption {
  const { data, schema } = chartData;
  const columns = Object.keys(data);

  if (columns.length === 0) {
    return {};
  }

  // Get value from first column, first row
  const valueField = config.value_field || columns[0];
  const value = (data[valueField]?.[0] as number) || 0;

  // Default min/max
  const min = config.min_value ?? 0;
  const max = config.max_value ?? 100;

  // Build axis colors from thresholds or use defaults
  const axisLineColors: [number, string][] = config.thresholds
    ? config.thresholds.map((t) => [(t.value - min) / (max - min), t.color])
    : [
        [0.3, "#67e0e3"],
        [0.7, "#37a2da"],
        [1, "#fd666d"],
      ];

  return {
    ...themeOptions,
    title: config.title
      ? {
          text: config.title,
          subtext: config.subtitle,
          left: "center",
          top: "5%",
        }
      : undefined,
    tooltip: {
      ...(themeOptions.tooltip as object || {}),
      formatter: `{a} <br/>{b} : {c}`,
    },
    series: [
      {
        name: valueField,
        type: "gauge",
        center: ["50%", "60%"],
        radius: "80%",
        min,
        max,
        splitNumber: 10,
        axisLine: {
          lineStyle: {
            width: 20,
            color: axisLineColors,
          },
        },
        pointer: {
          itemStyle: {
            color: "auto",
          },
        },
        axisTick: {
          distance: -20,
          length: 8,
          lineStyle: {
            color: "#fff",
            width: 2,
          },
        },
        splitLine: {
          distance: -20,
          length: 20,
          lineStyle: {
            color: "#fff",
            width: 3,
          },
        },
        axisLabel: {
          color: "inherit",
          distance: 30,
          fontSize: 12,
        },
        detail: {
          valueAnimation: true,
          formatter: "{value}",
          fontSize: 24,
          offsetCenter: [0, "70%"],
          color: "inherit",
        },
        data: [
          {
            value,
            name: config.subtitle || valueField,
          },
        ],
      },
    ],
  };
}
