"use client";

import { useState, useEffect, useCallback } from "react";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Clock,
  Plus,
  Search,
  MoreHorizontal,
  Play,
  Pause,
  Trash2,
  AlertCircle,
  Loader2,
  RefreshCw,
  Globe,
  FileIcon,
  FolderSearch,
  AppWindow,
  CheckCircle,
  XCircle,
  ExternalLink,
} from "lucide-react";
import { listScheduledIngestions } from "@/lib/api";
import {
  triggerJob,
  pauseJob,
  enableJob,
  deleteJob,
} from "@/lib/scheduler-api";
import { ScheduleIngestionDialog } from "./schedule-ingestion-dialog";
import type { JobSummary, JobStatus, ExecutionStatus } from "@/types/scheduler";
import type { IngestionSourceType, ScheduledIngestionListFilters } from "@/types/ingestion";

const STATUS_COLORS: Record<JobStatus, string> = {
  enabled: "bg-green-500/10 text-green-700 border-green-500/30",
  paused: "bg-yellow-500/10 text-yellow-700 border-yellow-500/30",
  disabled: "bg-gray-500/10 text-gray-700 border-gray-500/30",
};

const EXECUTION_STATUS_ICONS: Record<ExecutionStatus, React.ReactNode> = {
  success: <CheckCircle className="h-4 w-4 text-green-500" />,
  failed: <XCircle className="h-4 w-4 text-red-500" />,
  running: <Loader2 className="h-4 w-4 text-blue-500 animate-spin" />,
  pending: <Clock className="h-4 w-4 text-yellow-500" />,
  cancelled: <XCircle className="h-4 w-4 text-gray-500" />,
  timeout: <AlertCircle className="h-4 w-4 text-orange-500" />,
};

const SOURCE_TYPE_ICONS: Record<IngestionSourceType, React.ReactNode> = {
  api: <Globe className="h-4 w-4" />,
  file: <FileIcon className="h-4 w-4" />,
  directory: <FolderSearch className="h-4 w-4" />,
  application: <AppWindow className="h-4 w-4" />,
};

export function ScheduledIngestions() {
  const [jobs, setJobs] = useState<JobSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [dialogOpen, setDialogOpen] = useState(false);
  const [actionLoading, setActionLoading] = useState<string | null>(null);

  const fetchJobs = useCallback(async () => {
    setLoading(true);
    setError(null);

    const filters: ScheduledIngestionListFilters = {
      search: search || undefined,
      status: statusFilter !== "all" ? (statusFilter as JobStatus) : undefined,
      limit: 50,
    };

    const result = await listScheduledIngestions(filters);

    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      setJobs(result.data.jobs);
    }

    setLoading(false);
  }, [search, statusFilter]);

  useEffect(() => {
    fetchJobs();
  }, [fetchJobs]);

  const handleTrigger = async (jobId: string) => {
    setActionLoading(jobId);
    const result = await triggerJob(jobId);
    setActionLoading(null);

    if (result.error) {
      setError(result.error);
    } else {
      fetchJobs();
    }
  };

  const handlePause = async (jobId: string) => {
    setActionLoading(jobId);
    const result = await pauseJob(jobId);
    setActionLoading(null);

    if (result.error) {
      setError(result.error);
    } else {
      fetchJobs();
    }
  };

  const handleEnable = async (jobId: string) => {
    setActionLoading(jobId);
    const result = await enableJob(jobId);
    setActionLoading(null);

    if (result.error) {
      setError(result.error);
    } else {
      fetchJobs();
    }
  };

  const handleDelete = async (jobId: string) => {
    if (!window.confirm("Are you sure you want to delete this scheduled ingestion?")) {
      return;
    }

    setActionLoading(jobId);
    const result = await deleteJob(jobId);
    setActionLoading(null);

    if (result.error) {
      setError(result.error);
    } else {
      fetchJobs();
    }
  };

  const formatNextRun = (nextRun: string | null) => {
    if (!nextRun) return "Not scheduled";
    const date = new Date(nextRun);
    return date.toLocaleString();
  };

  const formatLastRun = (lastRun: string | null) => {
    if (!lastRun) return "Never";
    const date = new Date(lastRun);
    const now = new Date();
    const diffMs = now.getTime() - date.getTime();
    const diffMins = Math.floor(diffMs / 60000);
    const diffHours = Math.floor(diffMins / 60);
    const diffDays = Math.floor(diffHours / 24);

    if (diffMins < 1) return "Just now";
    if (diffMins < 60) return `${diffMins}m ago`;
    if (diffHours < 24) return `${diffHours}h ago`;
    if (diffDays < 7) return `${diffDays}d ago`;
    return date.toLocaleDateString();
  };

  const getSourceType = (job: JobSummary): IngestionSourceType => {
    // Job config is not available in summary view, try to infer from tags
    if (job.tags.includes("api")) return "api";
    if (job.tags.includes("directory")) return "directory";
    return "file";
  };

  return (
    <div className="flex flex-col h-full gap-4">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <h3 className="text-lg font-semibold">Scheduled Ingestions</h3>
          <p className="text-sm text-muted-foreground">
            Automated data ingestion jobs running on a schedule
          </p>
        </div>
        <Button onClick={() => setDialogOpen(true)}>
          <Plus className="h-4 w-4 mr-2" />
          New Schedule
        </Button>
      </div>

      {/* Filters */}
      <div className="flex gap-4">
        <div className="relative flex-1 max-w-md">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
          <Input
            placeholder="Search by name..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="pl-9"
          />
        </div>
        <Select value={statusFilter} onValueChange={setStatusFilter}>
          <SelectTrigger className="w-40">
            <SelectValue placeholder="Status" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">All Status</SelectItem>
            <SelectItem value="enabled">Enabled</SelectItem>
            <SelectItem value="paused">Paused</SelectItem>
            <SelectItem value="disabled">Disabled</SelectItem>
          </SelectContent>
        </Select>
        <Button variant="outline" size="icon" onClick={fetchJobs} disabled={loading} aria-label="Refresh scheduled ingestions">
          <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} />
        </Button>
      </div>

      {/* Error */}
      {error && (
        <Alert variant="destructive">
          <AlertCircle className="h-4 w-4" />
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      {/* Table */}
      <Card className="flex-1">
        <CardContent className="p-0">
          {loading && jobs.length === 0 ? (
            <div className="flex items-center justify-center py-12">
              <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
            </div>
          ) : jobs.length === 0 ? (
            <div className="flex flex-col items-center justify-center py-12 text-center">
              <Clock className="h-12 w-12 text-muted-foreground/50 mb-4" />
              <p className="text-muted-foreground">No scheduled ingestions found</p>
              <p className="text-sm text-muted-foreground mb-4">
                Create your first scheduled ingestion to automate data loading
              </p>
              <Button onClick={() => setDialogOpen(true)}>
                <Plus className="h-4 w-4 mr-2" />
                Create Schedule
              </Button>
            </div>
          ) : (
            <Table className="min-w-[600px]">
              <TableHeader>
                <TableRow>
                  <TableHead>Name</TableHead>
                  <TableHead>Source</TableHead>
                  <TableHead>Schedule</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Last Run</TableHead>
                  <TableHead>Next Run</TableHead>
                  <TableHead className="text-right">Actions</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {jobs.map((job) => (
                  <TableRow key={job.id}>
                    <TableCell>
                      <div>
                        <p className="font-medium">{job.name}</p>
                        {job.description && (
                          <p className="text-xs text-muted-foreground truncate max-w-[200px]">
                            {job.description}
                          </p>
                        )}
                      </div>
                    </TableCell>
                    <TableCell>
                      <div className="flex items-center gap-2">
                        {SOURCE_TYPE_ICONS[getSourceType(job)]}
                        <span className="text-sm capitalize">{getSourceType(job)}</span>
                      </div>
                    </TableCell>
                    <TableCell>
                      <code className="text-xs bg-muted px-1.5 py-0.5 rounded">
                        {job.cron_expression}
                      </code>
                    </TableCell>
                    <TableCell>
                      <Badge variant="outline" className={STATUS_COLORS[job.status]}>
                        {job.status}
                      </Badge>
                    </TableCell>
                    <TableCell>
                      <div className="flex items-center gap-2">
                        {job.last_run_status && EXECUTION_STATUS_ICONS[job.last_run_status]}
                        <span className="text-sm">{formatLastRun(job.last_run_at)}</span>
                      </div>
                    </TableCell>
                    <TableCell>
                      <span className="text-sm">{formatNextRun(job.next_run_at)}</span>
                    </TableCell>
                    <TableCell className="text-right">
                      <DropdownMenu>
                        <DropdownMenuTrigger asChild>
                          <Button
                            variant="ghost"
                            size="icon"
                            disabled={actionLoading === job.id}
                            aria-label="Ingestion job actions"
                          >
                            {actionLoading === job.id ? (
                              <Loader2 className="h-4 w-4 animate-spin" />
                            ) : (
                              <MoreHorizontal className="h-4 w-4" />
                            )}
                          </Button>
                        </DropdownMenuTrigger>
                        <DropdownMenuContent align="end">
                          <DropdownMenuItem onClick={() => handleTrigger(job.id)}>
                            <Play className="h-4 w-4 mr-2" />
                            Run Now
                          </DropdownMenuItem>
                          {job.status === "enabled" ? (
                            <DropdownMenuItem onClick={() => handlePause(job.id)}>
                              <Pause className="h-4 w-4 mr-2" />
                              Pause
                            </DropdownMenuItem>
                          ) : (
                            <DropdownMenuItem onClick={() => handleEnable(job.id)}>
                              <Play className="h-4 w-4 mr-2" />
                              Enable
                            </DropdownMenuItem>
                          )}
                          <DropdownMenuItem asChild>
                            <a href={`/?tab=scheduler&job=${job.id}`}>
                              <ExternalLink className="h-4 w-4 mr-2" />
                              View in Scheduler
                            </a>
                          </DropdownMenuItem>
                          <DropdownMenuSeparator />
                          <DropdownMenuItem
                            className="text-destructive"
                            onClick={() => handleDelete(job.id)}
                          >
                            <Trash2 className="h-4 w-4 mr-2" />
                            Delete
                          </DropdownMenuItem>
                        </DropdownMenuContent>
                      </DropdownMenu>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>

      {/* Summary */}
      {jobs.length > 0 && (
        <div className="flex items-center justify-between text-sm text-muted-foreground">
          <span>
            Showing {jobs.length} scheduled ingestion{jobs.length !== 1 ? "s" : ""}
          </span>
          <span>
            {jobs.filter((j) => j.status === "enabled").length} enabled,{" "}
            {jobs.filter((j) => j.status === "paused").length} paused
          </span>
        </div>
      )}

      {/* Dialog */}
      <ScheduleIngestionDialog
        open={dialogOpen}
        onOpenChange={setDialogOpen}
        onSuccess={fetchJobs}
      />
    </div>
  );
}
