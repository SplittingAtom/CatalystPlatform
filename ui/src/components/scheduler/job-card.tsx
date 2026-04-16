"use client";

import { useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { JobStatusBadge, ExecutionStatusBadge } from "./job-status-badge";
import {
  Clock,
  GitBranch,
  Upload,
  Search,
  Code,
  MoreVertical,
  Play,
  Pause,
  Trash2,
  Edit,
  Calendar,
  CheckCircle,
  XCircle,
  Cog,
} from "lucide-react";
import type { JobSummary, JobType } from "@/types/scheduler";
import cronstrue from "cronstrue";

interface JobCardProps {
  job: JobSummary;
  onSelect: () => void;
  onTrigger: () => Promise<void>;
  onPause: () => Promise<void>;
  onEnable: () => Promise<void>;
  onDelete: () => Promise<void>;
}

const JOB_TYPE_ICONS: Record<string, typeof GitBranch> = {
  pipeline: GitBranch,
  ingestion: Upload,
  query: Search,
  script: Code,
  fusion_compaction: Cog,
};

export function JobCard({
  job,
  onSelect,
  onTrigger,
  onPause,
  onEnable,
  onDelete,
}: JobCardProps) {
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

  const formatNextRun = (dateString: string | null) => {
    if (!dateString) return "Not scheduled";
    const date = new Date(dateString);
    const now = new Date();
    const diffMs = date.getTime() - now.getTime();
    const diffMins = Math.floor(diffMs / 60000);
    const diffHours = Math.floor(diffMs / 3600000);
    const diffDays = Math.floor(diffMs / 86400000);

    if (diffMins < 1) return "in < 1 min";
    if (diffMins < 60) return `in ${diffMins} min`;
    if (diffHours < 24) return `in ${diffHours}h`;
    if (diffDays < 7) return `in ${diffDays}d`;
    return date.toLocaleDateString();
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
    <Card
      className="cursor-pointer hover:border-primary/50 transition-colors"
      onClick={onSelect}
    >
      <CardHeader className="pb-2">
        <div className="flex items-start justify-between">
          <div className="flex items-center gap-2">
            <div className="p-2 rounded-lg bg-primary/10">
              <Icon className="h-4 w-4 text-primary" />
            </div>
            <div>
              <CardTitle className="text-base font-medium">{job.name}</CardTitle>
              <p className="text-xs text-muted-foreground capitalize">
                {job.job_type}
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <JobStatusBadge status={job.status} size="sm" />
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
          </div>
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        {job.description && (
          <p className="text-sm text-muted-foreground line-clamp-2">
            {job.description}
          </p>
        )}

        {/* Schedule */}
        <div className="flex items-center gap-2 text-sm">
          <Clock className="h-4 w-4 text-muted-foreground" />
          <span className="text-muted-foreground">{cronDescription}</span>
        </div>

        {/* Next Run */}
        {job.status === "enabled" && job.next_run_at && (
          <div className="flex items-center gap-2 text-sm">
            <Calendar className="h-4 w-4 text-muted-foreground" />
            <span className="text-muted-foreground">
              Next: {formatNextRun(job.next_run_at)}
            </span>
          </div>
        )}

        {/* Last Run Status */}
        {job.last_run_status && (
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 text-sm text-muted-foreground">
              <span>Last run:</span>
              <ExecutionStatusBadge status={job.last_run_status} size="sm" />
            </div>
          </div>
        )}

        {/* Stats */}
        <div className="flex items-center justify-between pt-2 border-t">
          <div className="flex items-center gap-4 text-xs text-muted-foreground">
            <span>{job.run_count} runs</span>
            {successRate !== null && (
              <span className="flex items-center gap-1">
                {successRate >= 90 ? (
                  <CheckCircle className="h-3 w-3 text-green-500" />
                ) : successRate >= 50 ? (
                  <CheckCircle className="h-3 w-3 text-yellow-500" />
                ) : (
                  <XCircle className="h-3 w-3 text-red-500" />
                )}
                {successRate}% success
              </span>
            )}
          </div>

          {/* Tags */}
          {job.tags && job.tags.length > 0 && (
            <div className="flex gap-1">
              {job.tags.slice(0, 2).map((tag) => (
                <span
                  key={tag}
                  className="px-1.5 py-0.5 text-xs bg-muted rounded"
                >
                  {tag}
                </span>
              ))}
              {job.tags.length > 2 && (
                <span className="px-1.5 py-0.5 text-xs bg-muted rounded">
                  +{job.tags.length - 2}
                </span>
              )}
            </div>
          )}
        </div>
      </CardContent>
    </Card>
  );
}
