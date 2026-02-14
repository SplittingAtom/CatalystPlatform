"use client";

import { useState, useEffect } from "react";
import { BarChart3, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { getQueryAnalytics } from "@/lib/query-history-api";
import type { QueryAnalytics } from "@/types/query-history";

function Sparkline({ data }: { data: { date: string; count: number }[] }) {
  if (data.length === 0) return null;
  const maxCount = Math.max(...data.map((d) => d.count), 1);
  const barWidth = Math.max(4, Math.floor(280 / data.length) - 2);

  return (
    <svg width="100%" height="40" viewBox={`0 0 ${data.length * (barWidth + 2)} 40`}>
      {data.map((d, i) => {
        const height = Math.max(2, (d.count / maxCount) * 36);
        return (
          <rect
            key={d.date}
            x={i * (barWidth + 2)}
            y={40 - height}
            width={barWidth}
            height={height}
            rx={1}
            className="fill-primary/60"
          >
            <title>{`${d.date}: ${d.count} queries`}</title>
          </rect>
        );
      })}
    </svg>
  );
}

export function QueryAnalyticsDialog() {
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [analytics, setAnalytics] = useState<QueryAnalytics | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setLoading(true);
    setError(null);
    getQueryAnalytics(30)
      .then(setAnalytics)
      .catch((err) => setError(String(err)))
      .finally(() => setLoading(false));
  }, [open]);

  const successRate =
    analytics && analytics.total_queries > 0
      ? Math.round(
          (analytics.success_count / analytics.total_queries) * 100
        )
      : 0;

  function truncateSql(sql: string, max: number = 60) {
    const single = sql.replace(/\s+/g, " ").trim();
    return single.length <= max ? single : single.substring(0, max) + "...";
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button
          variant="ghost"
          size="icon"
          className="h-6 w-6"
          title="Query Analytics"
          aria-label="Query Analytics"
        >
          <BarChart3 className="h-3 w-3" />
        </Button>
      </DialogTrigger>
      <DialogContent className="sm:max-w-[480px]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <BarChart3 className="h-5 w-5" />
            Query Analytics (Last 30 days)
          </DialogTitle>
        </DialogHeader>

        {loading && (
          <div className="flex items-center justify-center py-12">
            <Loader2 className="h-6 w-6 animate-spin" />
          </div>
        )}

        {error && (
          <p className="text-sm text-destructive py-4">{error}</p>
        )}

        {analytics && !loading && (
          <div className="space-y-5">
            {/* Summary stats */}
            <div className="grid grid-cols-3 gap-3">
              <div className="bg-muted/50 rounded-lg p-3 text-center">
                <p className="text-2xl font-bold">
                  {analytics.total_queries.toLocaleString()}
                </p>
                <p className="text-xs text-muted-foreground">Total</p>
              </div>
              <div className="bg-muted/50 rounded-lg p-3 text-center">
                <p className="text-2xl font-bold text-green-500">
                  {successRate}%
                </p>
                <p className="text-xs text-muted-foreground">Success</p>
              </div>
              <div className="bg-muted/50 rounded-lg p-3 text-center">
                <p className="text-2xl font-bold">
                  {analytics.avg_duration_ms != null
                    ? `${Math.round(analytics.avg_duration_ms)}ms`
                    : "-"}
                </p>
                <p className="text-xs text-muted-foreground">Avg Duration</p>
              </div>
            </div>

            {/* Most Frequent */}
            {analytics.most_frequent.length > 0 && (
              <div>
                <h4 className="text-sm font-medium mb-2">Most Frequent Queries</h4>
                <div className="space-y-1.5 max-h-32 overflow-auto">
                  {analytics.most_frequent.slice(0, 5).map((item, i) => (
                    <div
                      key={i}
                      className="flex items-center gap-2 text-xs font-mono bg-muted/30 rounded px-2 py-1"
                    >
                      <span className="text-muted-foreground w-4">
                        {item.execution_count}x
                      </span>
                      <span className="truncate flex-1">
                        {truncateSql(item.sql, 50)}
                      </span>
                      {item.avg_duration_ms != null && (
                        <span className="text-muted-foreground flex-shrink-0">
                          ~{Math.round(item.avg_duration_ms)}ms
                        </span>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Slowest */}
            {analytics.slowest.length > 0 && (
              <div>
                <h4 className="text-sm font-medium mb-2">Slowest Queries</h4>
                <div className="space-y-1.5 max-h-32 overflow-auto">
                  {analytics.slowest.slice(0, 5).map((item, i) => (
                    <div
                      key={i}
                      className="flex items-center gap-2 text-xs font-mono bg-muted/30 rounded px-2 py-1"
                    >
                      <span className="text-red-400 w-14 flex-shrink-0">
                        {item.duration_ms?.toLocaleString()}ms
                      </span>
                      <span className="truncate flex-1">
                        {truncateSql(item.sql, 50)}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Daily Activity Sparkline */}
            {analytics.queries_per_day.length > 0 && (
              <div>
                <h4 className="text-sm font-medium mb-2">Daily Activity</h4>
                <Sparkline data={analytics.queries_per_day} />
              </div>
            )}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
