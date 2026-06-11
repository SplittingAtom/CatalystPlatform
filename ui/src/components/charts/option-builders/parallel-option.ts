/**
 * Parallel coordinates chart option builder
 */

import type { EChartsOption } from "@/lib/echarts";
import type { ChartConfig } from "@/types/charts";
import type { ChartData } from "./index";

export function buildParallelOption(
  chartData: ChartData,
  config: ChartConfig,
  themeOptions: Partial<EChartsOption>
): EChartsOption {
  const { data, schema } = chartData;
  const columns = Object.keys(data);

  if (columns.length < 2) {
    return {};
  }

  // Determine dimension fields
  const dimensionFields = config.dimension_fields && config.dimension_fields.length > 0
    ? config.dimension_fields
    : columns;

  // Find numeric vs categorical columns
  const numericTypes = ["long", "double", "float", "int", "integer", "number", "decimal"];
  const schemaMap = new Map(schema.map((s) => [s.name, s.type.toLowerCase()]));

  // Build parallel axes
  const parallelAxis = dimensionFields.map((field, idx) => {
    const fieldType = schemaMap.get(field) || "string";
    const isNumeric = numericTypes.some((t) => fieldType.includes(t));
    const values = data[field] as unknown[];

    if (isNumeric) {
      const numValues = values.filter((v) => v !== null && v !== undefined) as number[];
      return {
        dim: idx,
        name: field,
        type: "value" as const,
        min: Math.min(...numValues),
        max: Math.max(...numValues),
      };
    } else {
      const uniqueValues = [...new Set(values.map(String))];
      return {
        dim: idx,
        name: field,
        type: "category" as const,
        data: uniqueValues,
      };
    }
  });

  // Build data rows
  const rowCount = (data[dimensionFields[0]] as unknown[])?.length || 0;
  const seriesData: Array<Array<unknown>> = [];

  for (let i = 0; i < rowCount; i++) {
    const row = dimensionFields.map((field) => data[field]?.[i]);
    seriesData.push(row);
  }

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
        const p = params as { data: unknown[] };
        return dimensionFields
          .map((field, idx) => `${field}: ${p.data[idx]}`)
          .join("<br/>");
      },
    },
    parallelAxis,
    parallel: {
      left: "5%",
      right: "13%",
      bottom: "10%",
      top: config.title ? "15%" : "10%",
      parallelAxisDefault: {
        type: "value",
        nameLocation: "end",
        nameGap: 20,
        nameTextStyle: {
          fontSize: 12,
        },
      },
    },
    series: [
      {
        type: "parallel",
        lineStyle: {
          width: 1,
          opacity: 0.5,
        },
        emphasis: {
          lineStyle: {
            width: 2,
            opacity: 1,
          },
        },
        data: seriesData,
      },
    ],
    color: config.colors || (themeOptions.color as string[]),
  };
}
