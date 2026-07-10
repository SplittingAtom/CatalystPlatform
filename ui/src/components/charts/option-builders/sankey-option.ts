/**
 * Sankey diagram option builder
 */

import type { EChartsOption } from "@/lib/echarts";
import type { ChartConfig } from "@/types/charts";
import type { ChartData } from "./index";

export function buildSankeyOption(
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
  const sourceField = config.source_field || columns[0];
  const targetField = config.target_field || columns[1];
  const valueField = config.link_value_field || config.series?.[0]?.field || columns[2];

  const sources = data[sourceField] as unknown[];
  const targets = data[targetField] as unknown[];
  const values = data[valueField] as number[];

  // Build nodes from unique sources and targets
  const nodeSet = new Set<string>();
  sources.forEach((s) => nodeSet.add(String(s)));
  targets.forEach((t) => nodeSet.add(String(t)));
  const nodes = Array.from(nodeSet).map((name) => ({ name }));

  // Build links
  const links = sources.map((source, i) => ({
    source: String(source),
    target: String(targets[i]),
    value: values[i] || 0,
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
      triggerOn: "mousemove",
      formatter: (params: unknown) => {
        const p = params as { data: { source?: string; target?: string; value?: number; name?: string } };
        if (p.data.source && p.data.target) {
          return `${p.data.source} → ${p.data.target}: ${p.data.value}`;
        }
        return p.data.name || "";
      },
    },
    series: [
      {
        type: "sankey",
        data: nodes,
        links,
        emphasis: {
          focus: "adjacency",
        },
        lineStyle: {
          color: "gradient",
          curveness: 0.5,
        },
        label: {
          show: config.show_labels !== false,
          position: "right",
        },
        nodeAlign: "justify",
        layoutIterations: 32,
      },
    ],
    color: config.colors || (themeOptions.color as string[]),
  };
}
