"use client";

import { useEffect, useRef, useMemo, useCallback } from "react";
import { useTheme } from "next-themes";
import { echarts, type EChartsInstance, type EChartsOption } from "@/lib/echarts";
import type { PlanNode, PlanSummary } from "./explain-plan-parser";
import {
  computeRelativeCost,
  getCostColor,
  computeSummary,
  flattenTree,
} from "./explain-plan-parser";
import { Clock, Rows3, Search, Layers } from "lucide-react";

// ---------------------------------------------------------------------------
// ECharts tree data types
// ---------------------------------------------------------------------------

interface TreeDataNode {
  name: string;
  value: string;
  itemStyle: {
    color: string;
    borderColor: string;
  };
  label: {
    formatter: string;
    color: string;
  };
  tooltip: {
    formatter: string;
  };
  children?: TreeDataNode[];
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function formatRows(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
  return String(n);
}

function formatTime(ms: number): string {
  if (ms >= 1000) return `${(ms / 1000).toFixed(2)}s`;
  if (ms >= 1) return `${ms.toFixed(2)}ms`;
  return `${(ms * 1000).toFixed(0)}µs`;
}

function operatorLabel(node: PlanNode): string {
  const rows = node.actualRows ?? node.rows;
  const parts = [node.operator];
  if (rows !== undefined) parts.push(`${formatRows(rows)} rows`);
  if (node.time !== undefined) parts.push(formatTime(node.time));
  return parts.join("\n");
}

function tooltipHtml(node: PlanNode): string {
  const lines: string[] = [`<b>${escapeHtml(node.operator)}</b>`];
  if (node.rows !== undefined) lines.push(`Est. Rows: ${node.rows.toLocaleString()}`);
  if (node.actualRows !== undefined) lines.push(`Actual Rows: ${node.actualRows.toLocaleString()}`);
  if (node.time !== undefined) lines.push(`Time: ${formatTime(node.time)}`);
  if (node.cost !== undefined) lines.push(`Cost: ${node.cost.toFixed(2)}`);
  if (node.details.length > 0) {
    lines.push("<hr style='margin:4px 0;border-color:rgba(255,255,255,0.2)'/>");
    for (const d of node.details.slice(0, 8)) {
      lines.push(`<span style="opacity:0.85">${escapeHtml(d)}</span>`);
    }
    if (node.details.length > 8) {
      lines.push(`<span style="opacity:0.6">...and ${node.details.length - 8} more</span>`);
    }
  }
  return lines.join("<br/>");
}

function escapeHtml(s: string): string {
  return s
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function planNodeToTreeData(
  node: PlanNode,
  maxTime: number | undefined,
  isDark: boolean
): TreeDataNode {
  const cost = computeRelativeCost(node, maxTime);
  const color = maxTime ? getCostColor(cost) : (isDark ? "#7aa2f7" : "#5470c6");
  const borderColor = maxTime ? getCostColor(cost) : (isDark ? "#7aa2f780" : "#5470c680");
  const textColor = isDark ? "#e0e0e0" : "#333333";

  return {
    name: node.operator,
    value: node.id,
    itemStyle: { color, borderColor },
    label: {
      formatter: operatorLabel(node),
      color: textColor,
    },
    tooltip: {
      formatter: tooltipHtml(node),
    },
    children: node.children.map((c) =>
      planNodeToTreeData(c, maxTime, isDark)
    ),
  };
}

// ---------------------------------------------------------------------------
// Summary bar
// ---------------------------------------------------------------------------

interface SummaryBarProps {
  summary: PlanSummary;
  executionTime?: number;
}

function SummaryBar({ summary, executionTime }: SummaryBarProps) {
  const items: Array<{ icon: typeof Clock; label: string; value: string }> = [];

  const totalTime = executionTime ?? summary.totalTime;
  if (totalTime !== undefined) {
    items.push({ icon: Clock, label: "Total Time", value: formatTime(totalTime) });
  }
  if (summary.rowsScanned !== undefined) {
    items.push({ icon: Search, label: "Rows Scanned", value: formatRows(summary.rowsScanned) });
  }
  if (summary.totalRows !== undefined) {
    items.push({ icon: Rows3, label: "Rows Returned", value: formatRows(summary.totalRows) });
  }
  items.push({ icon: Layers, label: "Operators", value: String(summary.nodeCount) });

  if (items.length === 0) return null;

  return (
    <div className="flex items-center gap-4 px-3 py-2 border rounded-md bg-muted/40 text-sm mb-3 flex-wrap">
      {items.map(({ icon: Icon, label, value }) => (
        <div key={label} className="flex items-center gap-1.5">
          <Icon className="h-3.5 w-3.5 text-muted-foreground" />
          <span className="text-muted-foreground">{label}:</span>
          <span className="font-medium">{value}</span>
        </div>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Tree chart component
// ---------------------------------------------------------------------------

interface ExplainPlanVisualProps {
  root: PlanNode;
  executionTime?: number;
}

export function ExplainPlanVisual({ root, executionTime }: ExplainPlanVisualProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<EChartsInstance | null>(null);
  const { resolvedTheme } = useTheme();

  const isDark = resolvedTheme === "dark" || resolvedTheme === "tokyo-night";

  const summary = useMemo(() => computeSummary(root), [root]);
  const allNodes = useMemo(() => flattenTree(root), [root]);
  const maxTime = useMemo(() => {
    const times = allNodes.map((n) => n.time).filter((t): t is number => t !== undefined);
    return times.length > 0 ? times.reduce((a, b) => Math.max(a, b)) : undefined;
  }, [allNodes]);

  const treeData = useMemo(
    () => planNodeToTreeData(root, maxTime, isDark),
    [root, maxTime, isDark]
  );

  const buildOptions = useCallback((): EChartsOption => {
    const lineColor = isDark ? "#555" : "#ccc";
    const nodeCount = allNodes.length;

    // Compute layout direction and sizing based on tree shape
    const orient = nodeCount > 6 ? "TB" : "LR";
    const symbolSize = nodeCount > 15 ? [100, 40] : [120, 48];

    return {
      backgroundColor: "transparent",
      tooltip: {
        trigger: "item",
        triggerOn: "mousemove",
        backgroundColor: isDark ? "#1e1e2e" : "#fff",
        borderColor: isDark ? "#444" : "#ddd",
        textStyle: {
          color: isDark ? "#e0e0e0" : "#333",
          fontSize: 12,
        },
        extraCssText: "max-width:400px;white-space:pre-wrap;",
      },
      series: [
        {
          type: "tree",
          data: [treeData],
          layout: "orthogonal",
          orient,
          symbol: "roundRect",
          symbolSize,
          edgeShape: "polyline",
          edgeForkPosition: "50%",
          initialTreeDepth: -1, // expand all
          roam: true, // zoom and pan
          label: {
            position: orient === "TB" ? "bottom" : "right",
            verticalAlign: "middle",
            fontSize: 11,
            lineHeight: 14,
            distance: 8,
          },
          leaves: {
            label: {
              position: orient === "TB" ? "bottom" : "right",
            },
          },
          lineStyle: {
            color: lineColor,
            width: 1.5,
            curveness: 0.3,
          },
          itemStyle: {
            borderWidth: 2,
          },
          emphasis: {
            focus: "ancestor",
            itemStyle: {
              borderWidth: 3,
              shadowBlur: 8,
              shadowColor: "rgba(0,0,0,0.3)",
            },
          },
          animationDuration: 400,
          animationEasingUpdate: "quinticInOut",
        },
      ],
    };
  }, [treeData, isDark, allNodes.length]);

  // Single consolidated effect: init, update, resize, and dispose
  useEffect(() => {
    if (!containerRef.current) return;

    const instance = echarts.init(containerRef.current);
    chartRef.current = instance;
    instance.setOption(buildOptions(), true);

    const handleResize = () => instance.resize();
    window.addEventListener("resize", handleResize);

    const resizeObserver = new ResizeObserver(() => instance.resize());
    resizeObserver.observe(containerRef.current);

    return () => {
      window.removeEventListener("resize", handleResize);
      resizeObserver.disconnect();
      instance.dispose();
      chartRef.current = null;
    };
  }, [buildOptions, resolvedTheme]);

  return (
    <div className="flex flex-col h-full">
      <SummaryBar summary={summary} executionTime={executionTime} />
      <div className="flex-1 border rounded-md bg-muted/10 min-h-0 relative">
        <div ref={containerRef} className="w-full h-full min-h-[360px]" />
        <div className="absolute bottom-2 right-2 text-[10px] text-muted-foreground/60">
          Scroll to zoom &middot; Drag to pan
        </div>
      </div>
    </div>
  );
}
