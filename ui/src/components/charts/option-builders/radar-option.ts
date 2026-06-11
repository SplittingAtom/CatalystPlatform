/**
 * Radar chart option builder
 */

import type { EChartsOption } from "@/lib/echarts";
import type { ChartConfig } from "@/types/charts";
import type { ChartData } from "./index";

export function buildRadarOption(
  chartData: ChartData,
  config: ChartConfig,
  themeOptions: Partial<EChartsOption>
): EChartsOption {
  const { data, schema } = chartData;
  const columns = Object.keys(data);

  if (columns.length < 2) {
    return {};
  }

  // First column is typically the series name/category
  const categoryField = config.x_axis?.field || columns[0];
  const valueColumns = columns.filter((c) => c !== categoryField);

  // Build indicators from value columns or config
  const indicators = config.indicators && config.indicators.length > 0
    ? config.indicators
    : valueColumns.map((col) => {
        const values = data[col] as number[];
        const maxVal = Math.max(...values.filter((v) => v !== null && v !== undefined));
        return { name: col, max: Math.ceil(maxVal * 1.2) }; // 20% headroom
      });

  // Build series data
  const categories = data[categoryField] as unknown[];
  const uniqueCategories = [...new Set(categories.map(String))];

  const seriesData = uniqueCategories.map((cat) => {
    const values = valueColumns.map((col) => {
      const colData = data[col] as number[];
      const catIndex = categories.findIndex((c) => String(c) === cat);
      return catIndex >= 0 ? colData[catIndex] : 0;
    });
    return {
      name: cat,
      value: values,
    };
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
      trigger: "item",
    },
    legend: config.show_legend !== false
      ? {
          ...(themeOptions.legend as object || {}),
          data: uniqueCategories,
          bottom: 0,
        }
      : undefined,
    radar: {
      shape: config.radar_shape || "polygon",
      indicator: indicators,
      center: ["50%", "55%"],
      radius: "60%",
    },
    series: [
      {
        type: "radar",
        data: seriesData,
        emphasis: {
          lineStyle: {
            width: 4,
          },
        },
        label: {
          show: config.show_labels,
        },
        areaStyle: {
          opacity: 0.3,
        },
      },
    ],
    color: config.colors || (themeOptions.color as string[]),
  };
}
