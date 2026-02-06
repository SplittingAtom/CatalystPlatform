"use client";

import { useState, useEffect, useCallback } from "react";
import { Button } from "@/components/ui/button";
import { JobList } from "./job-list";
import { JobSearch } from "./job-search";
import { JobEditor } from "./job-editor";
import { CreateJobDialog } from "./create-job-dialog";
import { SchedulerStatusBar } from "./scheduler-status-bar";
import { Plus, RefreshCw, Loader2, LayoutGrid, List } from "lucide-react";
import {
  listJobs,
  createJob,
  getJob,
  triggerJob,
  pauseJob,
  enableJob,
  deleteJob,
  getSchedulerState,
  pauseScheduler,
  resumeScheduler,
} from "@/lib/scheduler-api";
import type {
  Job,
  JobSummary,
  JobCreate,
  JobListFilters,
  SchedulerState,
} from "@/types/scheduler";

type View = "list" | "editor";
type LayoutView = "grid" | "table";

interface SchedulerTabProps {
  /** Job ID to auto-select on mount (from URL query param) */
  initialJobId?: string | null;
}

export function SchedulerTab({ initialJobId }: SchedulerTabProps = {}) {
  const [view, setView] = useState<View>("list");
  const [layoutView, setLayoutView] = useState<LayoutView>("grid");
  const [jobs, setJobs] = useState<JobSummary[]>([]);
  const [selectedJob, setSelectedJob] = useState<Job | null>(null);
  const [schedulerState, setSchedulerState] = useState<SchedulerState | null>(null);
  const [filters, setFilters] = useState<Partial<JobListFilters>>({
    sort_by: "updated",
    sort_order: "desc",
  });
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [showCreateDialog, setShowCreateDialog] = useState(false);

  const loadJobs = useCallback(async () => {
    const result = await listJobs(filters);
    if (result.data) {
      setJobs(result.data.jobs);
    }
  }, [filters]);

  const loadSchedulerState = async () => {
    const result = await getSchedulerState();
    if (result.data) {
      setSchedulerState(result.data);
    }
  };

  useEffect(() => {
    const load = async () => {
      setLoading(true);
      await Promise.all([loadJobs(), loadSchedulerState()]);
      setLoading(false);
    };
    load();
  }, [loadJobs]);

  // Auto-select job if initialJobId is provided
  useEffect(() => {
    if (initialJobId && !loading) {
      const loadInitialJob = async () => {
        const result = await getJob(initialJobId);
        if (result.data) {
          setSelectedJob(result.data);
          setView("editor");
        } else if (result.error) {
          console.warn(`Failed to load job ${initialJobId}:`, result.error);
        }
      };
      loadInitialJob();
    }
  }, [initialJobId, loading]);

  const handleRefresh = async () => {
    setRefreshing(true);
    await Promise.all([loadJobs(), loadSchedulerState()]);
    setRefreshing(false);
  };

  const handleSelectJob = async (job: JobSummary) => {
    const result = await getJob(job.id);
    if (result.data) {
      setSelectedJob(result.data);
      setView("editor");
    }
  };

  const handleCreateJob = async (job: JobCreate) => {
    const result = await createJob(job);
    if (result.data) {
      await loadJobs();
    }
  };

  const handleTriggerJob = async (jobId: string) => {
    await triggerJob(jobId);
    await loadJobs();
  };

  const handlePauseJob = async (jobId: string) => {
    await pauseJob(jobId);
    await loadJobs();
  };

  const handleEnableJob = async (jobId: string) => {
    await enableJob(jobId);
    await loadJobs();
  };

  const handleDeleteJob = async (jobId: string) => {
    await deleteJob(jobId);
    await loadJobs();
  };

  const handleUpdateJob = (updatedJob: Job) => {
    setSelectedJob(updatedJob);
    loadJobs();
  };

  const handleDeleteSelectedJob = () => {
    setSelectedJob(null);
    setView("list");
    loadJobs();
  };

  const handlePauseScheduler = async (reason?: string) => {
    const result = await pauseScheduler(reason);
    if (result.data) {
      setSchedulerState(result.data);
    }
  };

  const handleResumeScheduler = async () => {
    const result = await resumeScheduler();
    if (result.data) {
      setSchedulerState(result.data);
    }
  };

  if (loading) {
    return (
      <div className="h-full flex items-center justify-center">
        <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
      </div>
    );
  }

  if (view === "editor" && selectedJob) {
    return (
      <div className="h-full">
        <JobEditor
          job={selectedJob}
          onBack={() => {
            setView("list");
            setSelectedJob(null);
          }}
          onUpdate={handleUpdateJob}
          onDelete={handleDeleteSelectedJob}
        />
      </div>
    );
  }

  return (
    <div className="h-full flex flex-col gap-4">
      {/* Scheduler Status Bar */}
      {schedulerState && (
        <SchedulerStatusBar
          state={schedulerState}
          onPause={handlePauseScheduler}
          onResume={handleResumeScheduler}
        />
      )}

      {/* Header */}
      <div className="flex items-center justify-between">
        <h2 className="text-2xl font-semibold">Scheduled Jobs</h2>
        <div className="flex items-center gap-2">
          {/* View Toggle */}
          <div className="flex items-center border rounded-md">
            <Button
              variant={layoutView === "grid" ? "secondary" : "ghost"}
              size="icon"
              className="h-9 w-9 rounded-r-none"
              onClick={() => setLayoutView("grid")}
              aria-label="Grid view"
            >
              <LayoutGrid className="h-4 w-4" />
            </Button>
            <Button
              variant={layoutView === "table" ? "secondary" : "ghost"}
              size="icon"
              className="h-9 w-9 rounded-l-none border-l"
              onClick={() => setLayoutView("table")}
              aria-label="Table view"
            >
              <List className="h-4 w-4" />
            </Button>
          </div>
          <Button
            variant="outline"
            size="icon"
            onClick={handleRefresh}
            disabled={refreshing}
            aria-label="Refresh jobs"
          >
            <RefreshCw
              className={`h-4 w-4 ${refreshing ? "animate-spin" : ""}`}
            />
          </Button>
          <Button onClick={() => setShowCreateDialog(true)}>
            <Plus className="h-4 w-4 mr-2" />
            New Job
          </Button>
        </div>
      </div>

      {/* Search and Filters */}
      <JobSearch filters={filters} onChange={setFilters} />

      {/* Job List */}
      <div className="flex-1 overflow-auto">
        <JobList
          jobs={jobs}
          loading={loading}
          layoutView={layoutView}
          onSelectJob={handleSelectJob}
          onTriggerJob={handleTriggerJob}
          onPauseJob={handlePauseJob}
          onEnableJob={handleEnableJob}
          onDeleteJob={handleDeleteJob}
        />
      </div>

      {/* Create Job Dialog */}
      <CreateJobDialog
        open={showCreateDialog}
        onOpenChange={setShowCreateDialog}
        onSubmit={handleCreateJob}
      />
    </div>
  );
}
