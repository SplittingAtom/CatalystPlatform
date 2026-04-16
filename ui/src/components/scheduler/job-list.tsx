"use client";

import { useState } from "react";
import { JobCard } from "./job-card";
import { JobStatusBadge, ExecutionStatusBadge } from "./job-status-badge";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  Calendar,
  Loader2,
  GitBranch,
  Upload,
  Search,
  Code,
  MoreVertical,
  Play,
  Pause,
  Trash2,
  Edit,
  CheckCircle,
  XCircle,
  Cog,
} from "lucide-react";
import type { JobSummary, JobType } from "@/types/scheduler";
import cronstrue from "cronstrue";

type LayoutView = "grid" | "table";

interface JobListProps {
  jobs: JobSummary[];
  loading: boolean;
  layoutView: LayoutView;
  onSelectJob: (job: JobSummary) => void;
  onTriggerJob: (jobId: string) => Promise<void>;
  onPauseJob: (jobId: string) => Promise<void>;
  onEnableJob: (jobId: string) => Promise<void>;
  onDeleteJob: (jobId: string) => Promise<void>;
}

const JOB_TYPE_ICONS: Record<string, typeof GitBranch> = {
  pipeline: GitBranch,
  ingestion: Upload,
  query: Search,
  script: Code,
  fusion_compaction: Cog,
};

function formatNextRun(dateString: string | null): string {
  if (!dateString) return "Not scheduled";
  const date = new Date(dateString);
  const now = new Date();
  const diffMs = date.getTime() - now.getTime();
  const diffMins = Math.floor(diffMs / 60000);
  const diffHours = Math.floor(diffMs / 3600000);
  const diffDays = Math.floor(diffMs / 86400000);

  if (diffMins < 1) return "< 1 min";
  if (diffMins < 60) return `${diffMins} min`;
  if (diffHours < 24) return `${diffHours}h`;
  if (diffDays < 7) return `${diffDays}d`;
  return date.toLocaleDateString();
}

function JobTableRow({
  job,
  onSelect,
  onTrigger,
  onPause,
  onEnable,
  onDelete,
}: {
  job: JobSummary;
  onSelect: () => void;
  onTrigger: () => Promise<void>;
  onPause: () => Promise<void>;
  onEnable: () => Promise<void>;
  onDelete: () => Promise<void>;
}) {
  const [isLoading, setIsLoading] = useState(false);
  const Icon = JOB_TYPE_ICONS[job.job_type] ?? Cog;

  const handleAction = async (action: () => Promise<void>) => {
    setIsLoading(true);
    try {
      await action();
    } finally {
      setIsLoading(false);
    }
  };

  let cronDescription = "";
  try {
    cronDescription = cronstrue.toString(job.cron_expression);
  } catch {
    cronDescription = job.cron_expression;
  }

  const successRate =
    job.run_count > 0
      ? Math.round((job.success_count / job.run_count) * 100)
      : null;

  return (
    <TableRow
      className="cursor-pointer hover:bg-muted/50"
      onClick={onSelect}
    >
      {/* Name & Type */}
      <TableCell>
        <div className="flex items-center gap-3">
          <div className="p-1.5 rounded-md bg-primary/10">
            <Icon className="h-4 w-4 text-primary" />
          </div>
          <div>
            <div className="font-medium">{job.name}</div>
            <div className="text-xs text-muted-foreground capitalize">
              {job.job_type}
            </div>
          </div>
        </div>
      </TableCell>

      {/* Status */}
      <TableCell>
        <JobStatusBadge status={job.status} size="sm" />
      </TableCell>

      {/* Schedule */}
      <TableCell className="text-sm text-muted-foreground max-w-[200px] truncate">
        {cronDescription}
      </TableCell>

      {/* Next Run */}
      <TableCell className="text-sm">
        {job.status === "enabled" && job.next_run_at ? (
          <span className="text-muted-foreground">
            {formatNextRun(job.next_run_at)}
          </span>
        ) : (
          <span className="text-muted-foreground">-</span>
        )}
      </TableCell>

      {/* Last Run */}
      <TableCell>
        {job.last_run_status ? (
          <ExecutionStatusBadge status={job.last_run_status} size="sm" />
        ) : (
          <span className="text-sm text-muted-foreground">-</span>
        )}
      </TableCell>

      {/* Success Rate */}
      <TableCell>
        {successRate !== null ? (
          <div className="flex items-center gap-1.5 text-sm">
            {successRate >= 90 ? (
              <CheckCircle className="h-3.5 w-3.5 text-green-500" />
            ) : successRate >= 50 ? (
              <CheckCircle className="h-3.5 w-3.5 text-yellow-500" />
            ) : (
              <XCircle className="h-3.5 w-3.5 text-red-500" />
            )}
            <span className="text-muted-foreground">{successRate}%</span>
          </div>
        ) : (
          <span className="text-sm text-muted-foreground">-</span>
        )}
      </TableCell>

      {/* Runs */}
      <TableCell className="text-sm text-muted-foreground">
        {job.run_count}
      </TableCell>

      {/* Actions */}
      <TableCell>
        <DropdownMenu>
          <DropdownMenuTrigger asChild onClick={(e) => e.stopPropagation()}>
            <Button variant="ghost" size="icon" className="h-8 w-8" aria-label="Job actions">
              <MoreVertical className="h-4 w-4" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem
              onClick={(e) => {
                e.stopPropagation();
                onSelect();
              }}
            >
              <Edit className="h-4 w-4 mr-2" />
              Edit
            </DropdownMenuItem>
            <DropdownMenuItem
              onClick={(e) => {
                e.stopPropagation();
                handleAction(onTrigger);
              }}
              disabled={isLoading}
            >
              <Play className="h-4 w-4 mr-2" />
              Run Now
            </DropdownMenuItem>
            <DropdownMenuSeparator />
            {job.status === "enabled" ? (
              <DropdownMenuItem
                onClick={(e) => {
                  e.stopPropagation();
                  handleAction(onPause);
                }}
                disabled={isLoading}
              >
                <Pause className="h-4 w-4 mr-2" />
                Pause
              </DropdownMenuItem>
            ) : (
              <DropdownMenuItem
                onClick={(e) => {
                  e.stopPropagation();
                  handleAction(onEnable);
                }}
                disabled={isLoading}
              >
                <Play className="h-4 w-4 mr-2" />
                Enable
              </DropdownMenuItem>
            )}
            <DropdownMenuSeparator />
            <DropdownMenuItem
              className="text-red-600 focus:text-red-600"
              onClick={(e) => {
                e.stopPropagation();
                handleAction(onDelete);
              }}
              disabled={isLoading}
            >
              <Trash2 className="h-4 w-4 mr-2" />
              Delete
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </TableCell>
    </TableRow>
  );
}

export function JobList({
  jobs,
  loading,
  layoutView,
  onSelectJob,
  onTriggerJob,
  onPauseJob,
  onEnableJob,
  onDeleteJob,
}: JobListProps) {
  if (loading) {
    return (
      <div className="flex items-center justify-center py-16">
        <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
      </div>
    );
  }

  if (jobs.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center py-16 text-muted-foreground">
        <Calendar className="h-16 w-16 mb-4 opacity-50" />
        <h3 className="text-lg font-medium">No scheduled jobs</h3>
        <p className="text-sm">Create your first job to get started</p>
      </div>
    );
  }

  // Table View
  if (layoutView === "table") {
    return (
      <div className="overflow-x-auto border rounded-lg">
        <Table className="min-w-[600px]">
          <TableHeader>
            <TableRow>
              <TableHead className="w-[250px]">Name</TableHead>
              <TableHead className="w-[100px]">Status</TableHead>
              <TableHead className="w-[200px]">Schedule</TableHead>
              <TableHead className="w-[100px]">Next Run</TableHead>
              <TableHead className="w-[100px]">Last Run</TableHead>
              <TableHead className="w-[100px]">Success</TableHead>
              <TableHead className="w-[80px]">Runs</TableHead>
              <TableHead className="w-[60px]"></TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {jobs.map((job) => (
              <JobTableRow
                key={job.id}
                job={job}
                onSelect={() => onSelectJob(job)}
                onTrigger={() => onTriggerJob(job.id)}
                onPause={() => onPauseJob(job.id)}
                onEnable={() => onEnableJob(job.id)}
                onDelete={() => onDeleteJob(job.id)}
              />
            ))}
          </TableBody>
        </Table>
      </div>
    );
  }

  // Grid View (default)
  return (
    <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
      {jobs.map((job) => (
        <JobCard
          key={job.id}
          job={job}
          onSelect={() => onSelectJob(job)}
          onTrigger={() => onTriggerJob(job.id)}
          onPause={() => onPauseJob(job.id)}
          onEnable={() => onEnableJob(job.id)}
          onDelete={() => onDeleteJob(job.id)}
        />
      ))}
    </div>
  );
}
