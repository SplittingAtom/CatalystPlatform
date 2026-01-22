"use client";

import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import {
  Server,
  Activity,
  Clock,
  Zap,
  TrendingUp,
  AlertTriangle,
  CheckCircle,
  XCircle,
} from "lucide-react";
import type { ReactorHealth, ReactorListResponse } from "@/types/reactor";

interface ReactorHealthCardProps {
  health: ReactorHealth | null;
  listData: ReactorListResponse | null;
}

export function ReactorHealthCard({ health, listData }: ReactorHealthCardProps) {
  if (!health) {
    return (
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        {[1, 2, 3, 4].map((i) => (
          <Card key={i} className="animate-pulse">
            <CardHeader className="pb-2">
              <div className="h-4 bg-muted rounded w-24" />
            </CardHeader>
            <CardContent>
              <div className="h-8 bg-muted rounded w-16" />
            </CardContent>
          </Card>
        ))}
      </div>
    );
  }

  const utilizationPercent =
    health.total_capacity > 0
      ? Math.round((health.current_load / health.total_capacity) * 100)
      : 0;

  const healthStatus = health.status === "healthy" ? "success" : health.status === "degraded" ? "warning" : "error";

  return (
    <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
      {/* System Status */}
      <Card>
        <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
          <CardTitle className="text-sm font-medium">System Status</CardTitle>
          {healthStatus === "success" ? (
            <CheckCircle className="h-4 w-4 text-green-500" />
          ) : healthStatus === "warning" ? (
            <AlertTriangle className="h-4 w-4 text-yellow-500" />
          ) : (
            <XCircle className="h-4 w-4 text-red-500" />
          )}
        </CardHeader>
        <CardContent>
          <div className="flex items-center gap-2">
            <Badge
              variant="outline"
              className={`capitalize ${
                healthStatus === "success"
                  ? "bg-green-100 text-green-700 dark:bg-green-900/30 dark:text-green-400"
                  : healthStatus === "warning"
                  ? "bg-yellow-100 text-yellow-700 dark:bg-yellow-900/30 dark:text-yellow-400"
                  : "bg-red-100 text-red-700 dark:bg-red-900/30 dark:text-red-400"
              } border-0`}
            >
              {health.status}
            </Badge>
          </div>
          <p className="text-xs text-muted-foreground mt-1">
            {health.active_reactors} of {health.total_reactors} active
          </p>
        </CardContent>
      </Card>

      {/* Capacity */}
      <Card>
        <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
          <CardTitle className="text-sm font-medium">Capacity</CardTitle>
          <TrendingUp className="h-4 w-4 text-muted-foreground" />
        </CardHeader>
        <CardContent>
          <div className="text-2xl font-bold">
            {health.current_load}/{health.total_capacity}
          </div>
          <div className="flex items-center gap-2 mt-1">
            <div className="flex-1 bg-muted rounded-full h-2">
              <div
                className={`h-2 rounded-full ${
                  utilizationPercent > 80
                    ? "bg-red-500"
                    : utilizationPercent > 50
                    ? "bg-yellow-500"
                    : "bg-green-500"
                }`}
                style={{ width: `${utilizationPercent}%` }}
              />
            </div>
            <span className="text-xs text-muted-foreground">{utilizationPercent}%</span>
          </div>
        </CardContent>
      </Card>

      {/* Pending Workloads */}
      <Card>
        <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
          <CardTitle className="text-sm font-medium">Pending</CardTitle>
          <Clock className="h-4 w-4 text-muted-foreground" />
        </CardHeader>
        <CardContent>
          <div className="text-2xl font-bold">{health.pending_workloads}</div>
          <p className="text-xs text-muted-foreground mt-1">
            Waiting for dispatch
          </p>
        </CardContent>
      </Card>

      {/* Running Workloads */}
      <Card>
        <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
          <CardTitle className="text-sm font-medium">Running</CardTitle>
          <Activity className="h-4 w-4 text-muted-foreground" />
        </CardHeader>
        <CardContent>
          <div className="text-2xl font-bold">{health.running_workloads}</div>
          <p className="text-xs text-muted-foreground mt-1">
            Currently executing
          </p>
        </CardContent>
      </Card>
    </div>
  );
}
