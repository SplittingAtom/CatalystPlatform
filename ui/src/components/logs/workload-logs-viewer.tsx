"use client";

import { useState, useEffect, useCallback } from "react";
import {
  Activity,
  RefreshCw,
  Search,
  Filter,
  ChevronDown,
  ChevronRight,
  User,
  Bot,
  AlertCircle,
  CheckCircle,
  Clock,
  XCircle,
  AlertTriangle,
  Info,
} from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import {
  listWorkloadLogs,
  getWorkloadLogStats,
} from "@/lib/reactor-api";
import type {
  WorkloadLogEntry,
  WorkloadLogFilter,
  WorkloadLogEventType,
  LogSeverity,
  WorkloadLogStats,
} from "@/types/reactor";

// Event type display configuration
const EVENT_TYPE_CONFIG: Record<
  WorkloadLogEventType,
  { label: string; color: string; icon: React.ComponentType<{ className?: string }> }
> = {
  created: { label: "Created", color: "bg-blue-100 text-blue-800 dark:bg-blue-900 dark:text-blue-200", icon: Activity },
  dispatched: { label: "Dispatched", color: "bg-purple-100 text-purple-800 dark:bg-purple-900 dark:text-purple-200", icon: Activity },
  started: { label: "Started", color: "bg-cyan-100 text-cyan-800 dark:bg-cyan-900 dark:text-cyan-200", icon: Clock },
  progress: { label: "Progress", color: "bg-gray-100 text-gray-800 dark:bg-gray-800 dark:text-gray-200", icon: Activity },
  completed: { label: "Completed", color: "bg-green-100 text-green-800 dark:bg-green-900 dark:text-green-200", icon: CheckCircle },
  failed: { label: "Failed", color: "bg-red-100 text-red-800 dark:bg-red-900 dark:text-red-200", icon: XCircle },
  timeout: { label: "Timeout", color: "bg-orange-100 text-orange-800 dark:bg-orange-900 dark:text-orange-200", icon: Clock },
  cancelled: { label: "Cancelled", color: "bg-amber-100 text-amber-800 dark:bg-amber-900 dark:text-amber-200", icon: XCircle },
  retry_scheduled: { label: "Retry Scheduled", color: "bg-yellow-100 text-yellow-800 dark:bg-yellow-900 dark:text-yellow-200", icon: RefreshCw },
  retry_started: { label: "Retry Started", color: "bg-yellow-100 text-yellow-800 dark:bg-yellow-900 dark:text-yellow-200", icon: RefreshCw },
  reactor_assigned: { label: "Reactor Assigned", color: "bg-indigo-100 text-indigo-800 dark:bg-indigo-900 dark:text-indigo-200", icon: Activity },
  reactor_reassigned: { label: "Reactor Reassigned", color: "bg-indigo-100 text-indigo-800 dark:bg-indigo-900 dark:text-indigo-200", icon: RefreshCw },
  reactor_unavailable: { label: "No Reactor", color: "bg-red-100 text-red-800 dark:bg-red-900 dark:text-red-200", icon: AlertCircle },
  validation_error: { label: "Validation Error", color: "bg-red-100 text-red-800 dark:bg-red-900 dark:text-red-200", icon: AlertCircle },
  dispatch_error: { label: "Dispatch Error", color: "bg-red-100 text-red-800 dark:bg-red-900 dark:text-red-200", icon: AlertCircle },
  callback_error: { label: "Callback Error", color: "bg-red-100 text-red-800 dark:bg-red-900 dark:text-red-200", icon: AlertCircle },
};

// Severity display configuration
const SEVERITY_CONFIG: Record<
  LogSeverity,
  { label: string; color: string; icon: React.ComponentType<{ className?: string }> }
> = {
  debug: { label: "Debug", color: "text-gray-500", icon: Info },
  info: { label: "Info", color: "text-blue-500", icon: Info },
  warning: { label: "Warning", color: "text-yellow-500", icon: AlertTriangle },
  error: { label: "Error", color: "text-red-500", icon: AlertCircle },
  critical: { label: "Critical", color: "text-red-700", icon: XCircle },
};

function formatDate(dateStr: string): string {
  const date = new Date(dateStr);
  return date.toLocaleString();
}

function formatRelativeTime(dateStr: string): string {
  const date = new Date(dateStr);
  const now = new Date();
  const diffMs = now.getTime() - date.getTime();
  const diffSecs = Math.floor(diffMs / 1000);
  const diffMins = Math.floor(diffSecs / 60);
  const diffHours = Math.floor(diffMins / 60);
  const diffDays = Math.floor(diffHours / 24);

  if (diffSecs < 60) return `${diffSecs}s ago`;
  if (diffMins < 60) return `${diffMins}m ago`;
  if (diffHours < 24) return `${diffHours}h ago`;
  return `${diffDays}d ago`;
}

interface LogEntryRowProps {
  entry: WorkloadLogEntry;
}

function LogEntryRow({ entry }: LogEntryRowProps) {
  const [expanded, setExpanded] = useState(false);
  const eventConfig = EVENT_TYPE_CONFIG[entry.event_type];
  const severityConfig = SEVERITY_CONFIG[entry.severity];
  const EventIcon = eventConfig.icon;
  const SeverityIcon = severityConfig.icon;

  return (
    <Collapsible open={expanded} onOpenChange={setExpanded}>
      <CollapsibleTrigger asChild>
        <div className="flex items-center gap-3 px-4 py-2 hover:bg-muted/50 cursor-pointer border-b">
          <Button variant="ghost" size="sm" className="h-6 w-6 p-0">
            {expanded ? (
              <ChevronDown className="h-4 w-4" />
            ) : (
              <ChevronRight className="h-4 w-4" />
            )}
          </Button>

          <SeverityIcon className={`h-4 w-4 ${severityConfig.color}`} />

          <span className="text-xs text-muted-foreground w-24 flex-shrink-0">
            {formatRelativeTime(entry.created_at)}
          </span>

          <Badge variant="outline" className={`${eventConfig.color} text-xs`}>
            <EventIcon className="h-3 w-3 mr-1" />
            {eventConfig.label}
          </Badge>

          <span className="text-sm flex-1 truncate">{entry.message}</span>

          <Badge variant="secondary" className="text-xs">
            {entry.module}
          </Badge>

          {entry.user_email ? (
            <div className="flex items-center gap-1 text-xs text-muted-foreground w-32 truncate">
              <User className="h-3 w-3" />
              {entry.user_email}
            </div>
          ) : entry.service_account_name ? (
            <div className="flex items-center gap-1 text-xs text-muted-foreground w-32 truncate">
              <Bot className="h-3 w-3" />
              {entry.service_account_name}
            </div>
          ) : (
            <div className="w-32" />
          )}
        </div>
      </CollapsibleTrigger>

      <CollapsibleContent>
        <div className="px-12 py-3 bg-muted/30 border-b space-y-2">
          <div className="grid grid-cols-2 gap-4 text-sm">
            <div>
              <span className="text-muted-foreground">Workload ID: </span>
              <code className="bg-muted px-1 rounded text-xs">{entry.workload_id}</code>
            </div>
            <div>
              <span className="text-muted-foreground">Time: </span>
              {formatDate(entry.created_at)}
            </div>
            {entry.ip_address && (
              <div>
                <span className="text-muted-foreground">IP: </span>
                {entry.ip_address}
              </div>
            )}
            {entry.request_id && (
              <div>
                <span className="text-muted-foreground">Request ID: </span>
                <code className="bg-muted px-1 rounded text-xs">{entry.request_id}</code>
              </div>
            )}
          </div>

          {entry.details && Object.keys(entry.details).length > 0 && (
            <div className="mt-2">
              <span className="text-muted-foreground text-sm">Details:</span>
              <pre className="mt-1 p-2 bg-muted rounded text-xs overflow-x-auto">
                {JSON.stringify(entry.details, null, 2)}
              </pre>
            </div>
          )}
        </div>
      </CollapsibleContent>
    </Collapsible>
  );
}

interface StatsCardProps {
  stats: WorkloadLogStats | null;
}

function StatsCard({ stats }: StatsCardProps) {
  if (!stats) return null;

  return (
    <div className="grid grid-cols-4 gap-4 mb-4">
      <Card>
        <CardContent className="pt-4">
          <div className="text-2xl font-bold">{stats.total_events.toLocaleString()}</div>
          <p className="text-xs text-muted-foreground">Total Events</p>
        </CardContent>
      </Card>
      <Card>
        <CardContent className="pt-4">
          <div className="text-2xl font-bold text-green-600">
            {(stats.by_event_type["completed"] || 0).toLocaleString()}
          </div>
          <p className="text-xs text-muted-foreground">Completed</p>
        </CardContent>
      </Card>
      <Card>
        <CardContent className="pt-4">
          <div className="text-2xl font-bold text-red-600">
            {(stats.by_event_type["failed"] || 0).toLocaleString()}
          </div>
          <p className="text-xs text-muted-foreground">Failed</p>
        </CardContent>
      </Card>
      <Card>
        <CardContent className="pt-4">
          <div className="text-2xl font-bold text-orange-600">
            {((stats.by_severity["error"] || 0) + (stats.by_severity["critical"] || 0)).toLocaleString()}
          </div>
          <p className="text-xs text-muted-foreground">Errors</p>
        </CardContent>
      </Card>
    </div>
  );
}

export function WorkloadLogsViewer() {
  const [logs, setLogs] = useState<WorkloadLogEntry[]>([]);
  const [stats, setStats] = useState<WorkloadLogStats | null>(null);
  const [loading, setLoading] = useState(false);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [total, setTotal] = useState(0);
  const [filters, setFilters] = useState<Partial<WorkloadLogFilter>>({});
  const [searchQuery, setSearchQuery] = useState("");
  const [autoRefresh, setAutoRefresh] = useState(false);
  const [showFilters, setShowFilters] = useState(false);

  const loadLogs = useCallback(async () => {
    setLoading(true);
    const appliedFilters: Partial<WorkloadLogFilter> = {
      ...filters,
      search: searchQuery || undefined,
    };

    const [logsResult, statsResult] = await Promise.all([
      listWorkloadLogs(appliedFilters, page, 50),
      getWorkloadLogStats(appliedFilters),
    ]);

    if (logsResult.data) {
      setLogs(logsResult.data.items);
      setTotalPages(logsResult.data.total_pages);
      setTotal(logsResult.data.total);
    }
    if (statsResult.data) {
      setStats(statsResult.data);
    }
    setLoading(false);
  }, [filters, searchQuery, page]);

  useEffect(() => {
    loadLogs();
  }, [loadLogs]);

  useEffect(() => {
    if (!autoRefresh) return;
    const interval = setInterval(loadLogs, 10000);
    return () => clearInterval(interval);
  }, [autoRefresh, loadLogs]);

  const handleSearch = (e: React.FormEvent) => {
    e.preventDefault();
    setPage(1);
    loadLogs();
  };

  const handleFilterChange = (key: keyof WorkloadLogFilter, value: string | undefined) => {
    setFilters((prev) => ({
      ...prev,
      [key]: value === "all" ? undefined : value,
    }));
    setPage(1);
  };

  return (
    <Card className="h-full flex flex-col">
      <CardHeader className="flex-shrink-0">
        <div className="flex items-center justify-between">
          <div>
            <CardTitle className="flex items-center gap-2">
              <Activity className="h-5 w-5" />
              Workload Logs
            </CardTitle>
            <CardDescription>
              View structured logs for workload lifecycle events
            </CardDescription>
          </div>
          <div className="flex items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              onClick={() => setShowFilters(!showFilters)}
            >
              <Filter className="h-4 w-4 mr-1" />
              Filters
            </Button>
            <Button
              variant={autoRefresh ? "default" : "outline"}
              size="sm"
              onClick={() => setAutoRefresh(!autoRefresh)}
            >
              {autoRefresh ? "Auto-refresh ON" : "Auto-refresh OFF"}
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={loadLogs}
              disabled={loading}
            >
              <RefreshCw className={`h-4 w-4 mr-1 ${loading ? "animate-spin" : ""}`} />
              Refresh
            </Button>
          </div>
        </div>

        {showFilters && (
          <div className="mt-4 p-4 bg-muted/50 rounded-lg space-y-4">
            <form onSubmit={handleSearch} className="flex gap-2">
              <div className="relative flex-1">
                <Search className="absolute left-3 top-1/2 transform -translate-y-1/2 h-4 w-4 text-muted-foreground" />
                <Input
                  placeholder="Search in message or details..."
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  className="pl-10"
                />
              </div>
              <Button type="submit">Search</Button>
            </form>

            <div className="grid grid-cols-4 gap-4">
              <div>
                <label className="text-sm font-medium">Module</label>
                <Select
                  value={filters.module || "all"}
                  onValueChange={(v) => handleFilterChange("module", v)}
                >
                  <SelectTrigger>
                    <SelectValue placeholder="All modules" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">All modules</SelectItem>
                    <SelectItem value="reactors">Reactors</SelectItem>
                    <SelectItem value="wrangling">Wrangling</SelectItem>
                    <SelectItem value="query">Query</SelectItem>
                    <SelectItem value="scheduler">Scheduler</SelectItem>
                  </SelectContent>
                </Select>
              </div>

              <div>
                <label className="text-sm font-medium">Event Type</label>
                <Select
                  value={(filters.event_types?.[0] as string) || "all"}
                  onValueChange={(v) =>
                    handleFilterChange(
                      "event_types",
                      v === "all" ? undefined : ([v] as unknown as string)
                    )
                  }
                >
                  <SelectTrigger>
                    <SelectValue placeholder="All events" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">All events</SelectItem>
                    {Object.entries(EVENT_TYPE_CONFIG).map(([type, config]) => (
                      <SelectItem key={type} value={type}>
                        {config.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>

              <div>
                <label className="text-sm font-medium">Severity</label>
                <Select
                  value={(filters.severities?.[0] as string) || "all"}
                  onValueChange={(v) =>
                    handleFilterChange(
                      "severities",
                      v === "all" ? undefined : ([v] as unknown as string)
                    )
                  }
                >
                  <SelectTrigger>
                    <SelectValue placeholder="All severities" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">All severities</SelectItem>
                    {Object.entries(SEVERITY_CONFIG).map(([sev, config]) => (
                      <SelectItem key={sev} value={sev}>
                        {config.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>

              <div className="flex items-end">
                <Button
                  variant="ghost"
                  onClick={() => {
                    setFilters({});
                    setSearchQuery("");
                    setPage(1);
                  }}
                >
                  Clear Filters
                </Button>
              </div>
            </div>
          </div>
        )}
      </CardHeader>

      <CardContent className="flex-1 overflow-hidden flex flex-col">
        <StatsCard stats={stats} />

        <div className="flex-1 border rounded-md overflow-auto">
          {loading && logs.length === 0 ? (
            <div className="flex items-center justify-center h-32">
              <RefreshCw className="h-6 w-6 animate-spin text-muted-foreground" />
            </div>
          ) : logs.length === 0 ? (
            <div className="flex items-center justify-center h-32 text-muted-foreground">
              No logs found
            </div>
          ) : (
            logs.map((entry) => <LogEntryRow key={entry.id} entry={entry} />)
          )}
        </div>

        {totalPages > 1 && (
          <div className="flex items-center justify-between mt-4">
            <span className="text-sm text-muted-foreground">
              Showing {(page - 1) * 50 + 1}-{Math.min(page * 50, total)} of {total} logs
            </span>
            <div className="flex gap-2">
              <Button
                variant="outline"
                size="sm"
                disabled={page <= 1}
                onClick={() => setPage(page - 1)}
              >
                Previous
              </Button>
              <span className="flex items-center px-3 text-sm">
                Page {page} of {totalPages}
              </span>
              <Button
                variant="outline"
                size="sm"
                disabled={page >= totalPages}
                onClick={() => setPage(page + 1)}
              >
                Next
              </Button>
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
