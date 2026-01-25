"use client";

import { Card, CardContent } from "@/components/ui/card";
import { Activity, Database, HardDrive, Clock } from "lucide-react";
import type { DatabaseInfo, OverallStatus } from "@/types/databases";

interface DatabaseStatusCardProps {
  databases: DatabaseInfo[];
  overallStatus: OverallStatus;
}

function formatUptime(seconds: number | null): string {
  if (seconds === null) return "N/A";

  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  const mins = Math.floor((seconds % 3600) / 60);

  if (days > 0) {
    return `${days}d ${hours}h`;
  } else if (hours > 0) {
    return `${hours}h ${mins}m`;
  } else {
    return `${mins}m`;
  }
}

export function DatabaseStatusCard({
  databases,
  overallStatus,
}: DatabaseStatusCardProps) {
  // Calculate aggregated metrics
  const totalConnections = databases.reduce((sum, db) => {
    return sum + (db.metrics?.active_connections || 0);
  }, 0);

  const totalSize = databases.reduce((sum, db) => {
    return sum + (db.metrics?.database_size_bytes || 0);
  }, 0);

  // Find max uptime
  const maxUptime = databases.reduce((max, db) => {
    const uptime = db.metrics?.uptime_seconds || 0;
    return uptime > max ? uptime : max;
  }, 0);

  // Format total size
  const formatSize = (bytes: number): string => {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(2)} KB`;
    if (bytes < 1024 * 1024 * 1024)
      return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
    return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
  };

  const statusColor =
    overallStatus === "healthy"
      ? "text-green-500"
      : overallStatus === "degraded"
      ? "text-yellow-500"
      : "text-red-500";

  const statusBg =
    overallStatus === "healthy"
      ? "bg-green-500/10"
      : overallStatus === "degraded"
      ? "bg-yellow-500/10"
      : "bg-red-500/10";

  return (
    <div className="grid gap-4 grid-cols-2 lg:grid-cols-4">
      {/* Overall Status */}
      <Card className={statusBg}>
        <CardContent className="p-4">
          <div className="flex items-center gap-3">
            <div className={`p-2 rounded-lg ${statusBg}`}>
              <Activity className={`h-5 w-5 ${statusColor}`} />
            </div>
            <div>
              <p className="text-sm text-muted-foreground">Overall</p>
              <p className={`text-lg font-semibold capitalize ${statusColor}`}>
                {overallStatus}
              </p>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* Active Connections */}
      <Card>
        <CardContent className="p-4">
          <div className="flex items-center gap-3">
            <div className="p-2 rounded-lg bg-blue-500/10">
              <Database className="h-5 w-5 text-blue-500" />
            </div>
            <div>
              <p className="text-sm text-muted-foreground">Active Conns</p>
              <p className="text-lg font-semibold">{totalConnections}</p>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* Total Size */}
      <Card>
        <CardContent className="p-4">
          <div className="flex items-center gap-3">
            <div className="p-2 rounded-lg bg-purple-500/10">
              <HardDrive className="h-5 w-5 text-purple-500" />
            </div>
            <div>
              <p className="text-sm text-muted-foreground">Total Size</p>
              <p className="text-lg font-semibold">{formatSize(totalSize)}</p>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* Uptime */}
      <Card>
        <CardContent className="p-4">
          <div className="flex items-center gap-3">
            <div className="p-2 rounded-lg bg-cyan-500/10">
              <Clock className="h-5 w-5 text-cyan-500" />
            </div>
            <div>
              <p className="text-sm text-muted-foreground">Uptime</p>
              <p className="text-lg font-semibold">{formatUptime(maxUptime)}</p>
            </div>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
