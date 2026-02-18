"use client";

import { useState, useRef, useEffect, useCallback } from "react";
import { BarChart3, Copy, Check, Loader2, Filter } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Skeleton } from "@/components/ui/skeleton";
import { toast } from "sonner";
import { getColumnStats, type ColumnStats } from "@/lib/api";
import { echarts, type EChartsInstance } from "@/lib/echarts";
import { useTheme } from "next-themes";

interface ColumnStatsPopoverProps {
  columnName: string;
  columnType: string;
  sql: string;
  onFilterValue?: (columnName: string, value: string, columnType: string) => void;
}

export function ColumnStatsPopover({ columnName, columnType, sql, onFilterValue }: ColumnStatsPopoverProps) {
  const [open, setOpen] = useState(false);
  const [stats, setStats] = useState<ColumnStats | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const chartRef = useRef<HTMLDivElement>(null);
  const chartInstance = useRef<EChartsInstance | null>(null);
  const { resolvedTheme } = useTheme();

  const fetchStats = useCallback(async () => {
    if (!sql) return;
    setLoading(true);
    setError(null);

    const response = await getColumnStats(sql, columnName);

    if (response.error) {
      setError(response.error);
      setStats(null);
    } else if (response.data) {
      setStats(response.data);
    }
    setLoading(false);
  }, [sql, columnName]);

  // Fetch on open
  useEffect(() => {
    if (open && !stats && !loading) {
      fetchStats();
    }
  }, [open, stats, loading, fetchStats]);

  // Render histogram chart
  useEffect(() => {
    if (!stats?.histogram || !chartRef.current) return;

    const { bins, counts } = stats.histogram;
    // Build labels from bin edges
    const labels = counts.map((_, i) => {
      const left = bins[i];
      const right = bins[i + 1];
      if (left === undefined || right === undefined) return "";
      return `${left.toLocaleString(undefined, { maximumFractionDigits: 1 })}`;
    });

    const isDark = resolvedTheme === "dark" || resolvedTheme === "tokyo-night";

    if (chartInstance.current) {
      chartInstance.current.dispose();
    }

    const instance = echarts.init(chartRef.current, undefined, {
      renderer: "canvas",
      width: 240,
      height: 100,
    });

    instance.setOption({
      grid: { left: 4, right: 4, top: 4, bottom: 16 },
      xAxis: {
        type: "category",
        data: labels,
        axisLabel: { show: false },
        axisTick: { show: false },
        axisLine: { lineStyle: { color: isDark ? "#3b4261" : "#e2e8f0" } },
      },
      yAxis: {
        type: "value",
        show: false,
      },
      tooltip: {
        trigger: "axis",
        formatter: (params: Array<{ dataIndex: number; value: number }>) => {
          const p = params[0];
          if (!p) return "";
          const left = bins[p.dataIndex];
          const right = bins[p.dataIndex + 1];
          return `${left?.toLocaleString()} - ${right?.toLocaleString()}<br/>Count: ${p.value.toLocaleString()}`;
        },
      },
      series: [
        {
          type: "bar",
          data: counts,
          itemStyle: {
            color: isDark ? "#7aa2f7" : "#3b82f6",
            borderRadius: [2, 2, 0, 0],
          },
          barWidth: "80%",
        },
      ],
    });

    chartInstance.current = instance;

    return () => {
      instance.dispose();
      chartInstance.current = null;
    };
  }, [stats?.histogram, resolvedTheme]);

  // Reset stats when SQL changes
  useEffect(() => {
    setStats(null);
    setError(null);
  }, [sql]);

  async function handleCopy() {
    if (!stats) return;

    const lines = [
      `Column: ${stats.column}`,
      `Type: ${stats.data_type}`,
      `Count: ${stats.count.toLocaleString()}`,
      `Nulls: ${stats.null_count.toLocaleString()} (${stats.count > 0 ? ((stats.null_count / stats.count) * 100).toFixed(1) : 0}%)`,
      `Distinct: ${stats.distinct_count?.toLocaleString() ?? "N/A"}`,
    ];

    if (stats.min !== null) {
      lines.push(`Min: ${stats.min}`, `Max: ${stats.max}`);
      if (stats.mean !== null) lines.push(`Mean: ${stats.mean.toFixed(4)}`);
      if (stats.stddev !== null) lines.push(`StdDev: ${stats.stddev.toFixed(4)}`);
    }

    if (stats.top_values) {
      lines.push("", "Top Values:");
      for (const [val, cnt] of stats.top_values) {
        lines.push(`  ${val}: ${cnt}`);
      }
    }

    try {
      await navigator.clipboard.writeText(lines.join("\n"));
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      toast.error("Failed to copy stats");
    }
  }

  const nullPct = stats && stats.count > 0
    ? ((stats.null_count / stats.count) * 100).toFixed(1)
    : "0";

  const numericTypes = ["BIGINT", "INTEGER", "SMALLINT", "TINYINT", "DOUBLE", "FLOAT", "REAL", "DECIMAL", "HUGEINT"];
  const isNumeric = stats ? numericTypes.some(t => stats.data_type.toUpperCase().includes(t)) : false;

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          className="inline-flex items-center justify-center h-4 w-4 rounded hover:bg-muted/80 text-muted-foreground/60 hover:text-muted-foreground transition-colors"
          onClick={(e) => {
            e.stopPropagation();
            setOpen((prev) => !prev);
          }}
          title="Column statistics"
          aria-label={`Statistics for ${columnName}`}
        >
          <BarChart3 className="h-3 w-3" />
        </button>
      </PopoverTrigger>
      <PopoverContent
        className="w-72 p-0"
        align="start"
        onClick={(e) => e.stopPropagation()}
      >
        {loading ? (
          <div className="p-4 space-y-3">
            <div className="flex items-center gap-2">
              <Loader2 className="h-4 w-4 animate-spin" />
              <span className="text-sm text-muted-foreground">Computing stats...</span>
            </div>
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-3/4" />
            <Skeleton className="h-4 w-2/3" />
          </div>
        ) : error ? (
          <div className="p-4">
            <p className="text-sm text-destructive">{error}</p>
          </div>
        ) : stats ? (
          <div>
            {/* Header */}
            <div className="flex items-center justify-between px-3 py-2 border-b bg-muted/30">
              <div className="flex items-center gap-2 min-w-0">
                <span className="font-medium text-sm truncate">{stats.column}</span>
                <span className="text-xs text-muted-foreground shrink-0">({stats.data_type})</span>
              </div>
              <Button
                variant="ghost"
                size="icon"
                className="h-6 w-6 shrink-0"
                onClick={handleCopy}
              >
                {copied ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
              </Button>
            </div>

            {/* Common stats */}
            <div className="px-3 py-2 border-b space-y-1">
              <StatRow label="Count" value={stats.count.toLocaleString()} />
              <StatRow label="Nulls" value={`${stats.null_count.toLocaleString()} (${nullPct}%)`} />
              <StatRow label="Distinct" value={stats.distinct_count?.toLocaleString() ?? "N/A"} />
            </div>

            {/* Numeric stats */}
            {isNumeric && (
              <div className="px-3 py-2 border-b space-y-1">
                <StatRow label="Min" value={formatNumber(stats.min)} />
                <StatRow label="Max" value={formatNumber(stats.max)} />
                <StatRow label="Mean" value={formatNumber(stats.mean)} />
                <StatRow label="StdDev" value={formatNumber(stats.stddev)} />
              </div>
            )}

            {/* Histogram */}
            {stats.histogram && (
              <div className="px-3 py-2 border-b">
                <p className="text-xs font-medium text-muted-foreground mb-1">Distribution</p>
                <div ref={chartRef} />
              </div>
            )}

            {/* Top values */}
            {stats.top_values && stats.top_values.length > 0 && (
              <div className="px-3 py-2">
                <p className="text-xs font-medium text-muted-foreground mb-2">Top Values</p>
                <div className="space-y-1.5">
                  {stats.top_values.map(([val, cnt]) => {
                    const maxCount = stats.top_values![0][1];
                    const pct = maxCount > 0 ? (cnt / maxCount) * 100 : 0;
                    const isClickable = !!onFilterValue;
                    return (
                      <div
                        key={val}
                        className={`flex items-center gap-2 text-xs group/row ${
                          isClickable ? "cursor-pointer rounded px-1 -mx-1 hover:bg-muted/60" : ""
                        }`}
                        onClick={isClickable ? () => {
                          onFilterValue(columnName, val, stats.data_type);
                          setOpen(false);
                        } : undefined}
                        title={isClickable ? `Filter where ${columnName} = ${val}` : undefined}
                      >
                        <div className="flex-1 min-w-0">
                          <div className="flex items-center gap-1.5">
                            <div
                              className="h-2.5 rounded-sm bg-primary/70 shrink-0"
                              style={{ width: `${Math.max(pct, 2)}%` }}
                            />
                            <span className="truncate">{val}</span>
                          </div>
                        </div>
                        {isClickable && (
                          <Filter className="h-3 w-3 text-muted-foreground/0 group-hover/row:text-muted-foreground shrink-0 transition-colors" />
                        )}
                        <span className="text-muted-foreground tabular-nums shrink-0">
                          {cnt.toLocaleString()}
                        </span>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}
          </div>
        ) : null}
      </PopoverContent>
    </Popover>
  );
}

function StatRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-center justify-between text-xs">
      <span className="text-muted-foreground">{label}</span>
      <span className="font-mono tabular-nums">{value}</span>
    </div>
  );
}

function formatNumber(val: number | null | undefined): string {
  if (val === null || val === undefined) return "N/A";
  if (Number.isInteger(val)) return val.toLocaleString();
  return val.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 4 });
}
