"use client";

import { useState } from "react";
import { ChevronDown, ChevronRight, Play, Loader2 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { UptimeSparkline } from "./uptime-sparkline";
import { triggerMonitor, updateMonitor, getHealLog } from "@/lib/health-monitor-api";
import type { MonitorWithSparkline, HealLogEntry, MonitorStatus } from "@/types/health-monitor";

interface MonitorRowProps {
  data: MonitorWithSparkline;
  onRefresh: () => void;
}

const STATUS_DOT: Record<MonitorStatus, string> = {
  passing: "bg-green-500",
  failing: "bg-red-500 animate-pulse",
  unknown: "bg-yellow-400",
  paused: "bg-muted-foreground/40",
};

const STATUS_BADGE: Record<MonitorStatus, string> = {
  passing: "bg-green-500/10 text-green-600 border-green-500/30",
  failing: "bg-red-500/10 text-red-600 border-red-500/30",
  unknown: "bg-yellow-500/10 text-yellow-600 border-yellow-500/30",
  paused: "bg-muted text-muted-foreground border-muted-foreground/30",
};

export function MonitorRow({ data, onRefresh }: MonitorRowProps) {
  const { monitor, sparkline, uptime_percentage } = data;
  const [expanded, setExpanded] = useState(false);
  const [triggering, setTriggering] = useState(false);
  const [toggling, setToggling] = useState(false);
  const [healLog, setHealLog] = useState<HealLogEntry[]>([]);
  const [healLogLoaded, setHealLogLoaded] = useState(false);

  async function handleTrigger() {
    setTriggering(true);
    try {
      await triggerMonitor(monitor.id);
      onRefresh();
    } finally {
      setTriggering(false);
    }
  }

  async function handleToggle(enabled: boolean) {
    setToggling(true);
    try {
      await updateMonitor(monitor.id, { enabled });
      onRefresh();
    } finally {
      setToggling(false);
    }
  }

  async function handleExpand() {
    const willExpand = !expanded;
    setExpanded(willExpand);

    if (willExpand && !healLogLoaded) {
      const res = await getHealLog(monitor.id);
      if (res.data) {
        setHealLog(res.data.entries);
        setHealLogLoaded(true);
      }
    }
  }

  const status = monitor.current_status;

  return (
    <div className="border rounded-lg p-4 space-y-3">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          <span className={`h-2.5 w-2.5 rounded-full ${STATUS_DOT[status]}`} />
          <span className="font-medium">{monitor.display_name}</span>
          <Badge variant="outline" className={STATUS_BADGE[status]}>
            {status}
          </Badge>
        </div>
        <div className="flex items-center gap-3">
          {uptime_percentage !== null && (
            <span className="text-sm text-muted-foreground tabular-nums">
              {uptime_percentage}%
            </span>
          )}
          <Switch
            checked={monitor.enabled}
            onCheckedChange={handleToggle}
            disabled={toggling}
            aria-label="Toggle monitor"
          />
          <Button
            variant="ghost"
            size="icon"
            className="h-7 w-7"
            onClick={handleTrigger}
            disabled={triggering || !monitor.enabled}
            title="Trigger manual run"
          >
            {triggering ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Play className="h-3.5 w-3.5" />
            )}
          </Button>
          <Button
            variant="ghost"
            size="icon"
            className="h-7 w-7"
            onClick={handleExpand}
          >
            {expanded ? (
              <ChevronDown className="h-4 w-4" />
            ) : (
              <ChevronRight className="h-4 w-4" />
            )}
          </Button>
        </div>
      </div>

      {/* Description */}
      {monitor.description && (
        <p className="text-sm text-muted-foreground pl-5">{monitor.description}</p>
      )}

      {/* Sparkline */}
      <div className="pl-5">
        <UptimeSparkline bars={sparkline} />
      </div>

      {/* Expanded Details */}
      {expanded && (
        <div className="pl-5 space-y-3 border-t pt-3">
          <div className="grid grid-cols-2 gap-4 text-sm">
            <div>
              <span className="text-muted-foreground">Schedule:</span>{" "}
              <code className="text-xs bg-muted px-1 py-0.5 rounded">
                {monitor.cron_expression}
              </code>
            </div>
            <div>
              <span className="text-muted-foreground">Failure threshold:</span>{" "}
              {monitor.consecutive_failure_threshold} consecutive
            </div>
            <div>
              <span className="text-muted-foreground">Heal cooldown:</span>{" "}
              {monitor.heal_cooldown_seconds}s
            </div>
            <div>
              <span className="text-muted-foreground">Max heals/hour:</span>{" "}
              {monitor.max_heals_per_hour}
            </div>
            <div>
              <span className="text-muted-foreground">Consecutive failures:</span>{" "}
              {monitor.consecutive_failures}
            </div>
            <div>
              <span className="text-muted-foreground">Last run:</span>{" "}
              {monitor.last_run_at
                ? new Date(monitor.last_run_at).toLocaleString()
                : "Never"}
            </div>
          </div>

          {/* Heal Log */}
          {healLog.length > 0 && (
            <div>
              <h4 className="text-sm font-medium mb-2">Recent Heal Attempts</h4>
              <div className="space-y-1">
                {healLog.map((entry) => (
                  <div
                    key={entry.id}
                    className="flex items-center gap-2 text-xs"
                  >
                    <Badge
                      variant="outline"
                      className={
                        entry.status === "success"
                          ? "bg-green-500/10 text-green-600 border-green-500/30"
                          : entry.status === "failure"
                          ? "bg-red-500/10 text-red-600 border-red-500/30"
                          : "bg-yellow-500/10 text-yellow-600 border-yellow-500/30"
                      }
                    >
                      {entry.status}
                    </Badge>
                    <span className="text-muted-foreground">
                      {new Date(entry.attempted_at).toLocaleString()}
                    </span>
                    <span>{entry.action}</span>
                    {entry.error_message && (
                      <span className="text-red-500 truncate max-w-xs">
                        {entry.error_message}
                      </span>
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
