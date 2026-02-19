"use client";

import { useState, useEffect, useCallback } from "react";
import { RefreshCw, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { MonitorRow } from "./monitor-row";
import { listMonitors } from "@/lib/health-monitor-api";
import type { MonitorWithSparkline } from "@/types/health-monitor";

const REFRESH_INTERVAL_MS = 30_000;

export function HealthMonitorTab() {
  const [monitors, setMonitors] = useState<MonitorWithSparkline[]>([]);
  const [summary, setSummary] = useState<Record<string, number>>({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const fetchData = useCallback(async (showSpinner = false) => {
    if (showSpinner) setRefreshing(true);
    try {
      const res = await listMonitors();
      if (res.data) {
        setMonitors(res.data.monitors);
        setSummary(res.data.summary);
        setError(null);
      } else {
        setError(res.error || "Failed to load monitors");
      }
    } catch (e) {
      setError(String(e));
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    fetchData();
    const interval = setInterval(() => fetchData(), REFRESH_INTERVAL_MS);
    return () => clearInterval(interval);
  }, [fetchData]);

  if (loading) {
    return (
      <div className="flex items-center justify-center py-12 text-muted-foreground">
        <Loader2 className="h-5 w-5 animate-spin mr-2" />
        Loading health monitors...
      </div>
    );
  }

  if (error) {
    return (
      <div className="text-center py-8 text-red-500">
        <p>{error}</p>
        <Button variant="outline" size="sm" className="mt-2" onClick={() => fetchData(true)}>
          Retry
        </Button>
      </div>
    );
  }

  const passing = summary.passing || 0;
  const failing = summary.failing || 0;
  const unknown = summary.unknown || 0;
  const paused = summary.paused || 0;

  return (
    <div className="space-y-4">
      {/* Summary bar */}
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3 text-sm">
          {passing > 0 && (
            <Badge variant="outline" className="bg-green-500/10 text-green-600 border-green-500/30">
              {passing} passing
            </Badge>
          )}
          {failing > 0 && (
            <Badge variant="outline" className="bg-red-500/10 text-red-600 border-red-500/30">
              {failing} failing
            </Badge>
          )}
          {unknown > 0 && (
            <Badge variant="outline" className="bg-yellow-500/10 text-yellow-600 border-yellow-500/30">
              {unknown} unknown
            </Badge>
          )}
          {paused > 0 && (
            <Badge variant="outline" className="text-muted-foreground">
              {paused} paused
            </Badge>
          )}
        </div>
        <Button
          variant="ghost"
          size="sm"
          onClick={() => fetchData(true)}
          disabled={refreshing}
        >
          {refreshing ? (
            <Loader2 className="h-4 w-4 animate-spin mr-1" />
          ) : (
            <RefreshCw className="h-4 w-4 mr-1" />
          )}
          Refresh
        </Button>
      </div>

      {/* Monitor rows */}
      {monitors.length === 0 ? (
        <div className="text-center py-8 text-muted-foreground">
          No health monitors configured.
        </div>
      ) : (
        <div className="space-y-3">
          {monitors.map((m) => (
            <MonitorRow
              key={m.monitor.id}
              data={m}
              onRefresh={() => fetchData()}
            />
          ))}
        </div>
      )}
    </div>
  );
}
