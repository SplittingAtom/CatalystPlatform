/**
 * Sunburst chart option builder
 */

import type { EChartsOption } from "@/lib/echarts";
import type { ChartConfig } from "@/types/charts";
import type { ChartData } from "./index";

interface SunburstNode {
  name: string;
  value?: number;
  children?: SunburstNode[];
}

// Internal type for building hierarchy (uses Record instead of array)
interface BuildNode {
  name: string;
  value?: number;
  children?: Record<string, BuildNode>;
}

/**
 * Build hierarchical tree from flat data using hierarchy fields
 */
function buildHierarchy(
  data: ChartData["data"],
  hierarchyFields: string[],
  valueField: string
): SunburstNode[] {
  const root: Record<string, BuildNode> = {};
  const rowCount = (data[hierarchyFields[0]] as unknown[])?.length || 0;

  for (let i = 0; i < rowCount; i++) {
    let currentLevel: Record<string, BuildNode> = root;

    hierarchyFields.forEach((field, fieldIdx) => {
      const value = String(data[field]?.[i] ?? "Unknown");
      const isLeaf = fieldIdx === hierarchyFields.length - 1;

      if (!currentLevel[value]) {
        currentLevel[value] = {
          name: value,
          children: isLeaf ? undefined : {},
          value: isLeaf ? (data[valueField]?.[i] as number) || 1 : undefined,
        };
      }

      if (!isLeaf) {
        if (!currentLevel[value].children) {
          currentLevel[value].children = {};
        }
        currentLevel = currentLevel[value].children!;
      } else if (currentLevel[value].value !== undefined) {
        // Accumulate values for duplicate leaf paths
        currentLevel[value].value = (currentLevel[value].value || 0) + ((data[valueField]?.[i] as number) || 1);
      }
    });
  }

  // Convert from object to array format
  function convertToArray(obj: Record<string, BuildNode>): SunburstNode[] {
    return Object.values(obj).map((node) => ({
      name: node.name,
      value: node.value,
      children: node.children ? convertToArray(node.children) : undefined,
    }));
  }

  return convertToArray(root);
}

export function buildSunburstOption(
  chartData: ChartData,
  config: ChartConfig,
  themeOptions: Partial<EChartsOption>
): EChartsOption {
  const { data } = chartData;
  const columns = Object.keys(data);

  if (columns.length < 2) {
    return {};
  }

  // Determine hierarchy fields and value field
  const hierarchyFields = config.hierarchy_fields && config.hierarchy_fields.length > 0
    ? config.hierarchy_fields
    : columns.slice(0, -1); // All but last column

  const valueField = config.series?.[0]?.field || columns[columns.length - 1];

  // Build hierarchical data
  const sunburstData = buildHierarchy(data, hierarchyFields, valueField);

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
        const p = params as { name: string; value: number; treePathInfo: Array<{ name: string }> };
        const path = p.treePathInfo?.map((n) => n.name).join(" → ") || p.name;
        return `${path}<br/>Value: ${p.value}`;
      },
    },
    series: [
      {
        type: "sunburst",
        data: sunburstData,
        radius: [0, "90%"],
        label: {
          show: config.show_labels !== false,
          rotate: "radial",
        },
        itemStyle: {
          borderRadius: 4,
          borderWidth: 2,
        },
        emphasis: {
          focus: "ancestor",
        },
        levels: [
          {},
          {
            r0: "15%",
            r: "35%",
            label: { align: "right" },
          },
          {
            r0: "35%",
            r: "70%",
            label: { align: "right" },
          },
          {
            r0: "70%",
            r: "72%",
            label: { position: "outside", padding: 3, silent: false },
            itemStyle: { borderWidth: 3 },
          },
        ],
      },
    ],
    color: config.colors || (themeOptions.color as string[]),
  };
}
