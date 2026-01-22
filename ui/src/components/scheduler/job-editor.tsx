"use client";

import { useState, useEffect } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { CronBuilder } from "./cron-builder";
import { JobStatusBadge } from "./job-status-badge";
import { ExecutionHistory } from "./execution-history";
import {
  ArrowLeft,
  Save,
  Play,
  Pause,
  Trash2,
  Settings,
  Clock,
  History,
  Loader2,
} from "lucide-react";
import type { Job, JobUpdate, JobExecution } from "@/types/scheduler";
import {
  updateJob,
  triggerJob,
  pauseJob,
  enableJob,
  deleteJob,
  getJobExecutions,
  cancelExecution,
} from "@/lib/scheduler-api";

interface JobEditorProps {
  job: Job;
  onBack: () => void;
  onUpdate: (job: Job) => void;
  onDelete: () => void;
}

export function JobEditor({ job, onBack, onUpdate, onDelete }: JobEditorProps) {
  const [name, setName] = useState(job.name);
  const [description, setDescription] = useState(job.description || "");
  const [cronExpression, setCronExpression] = useState(job.cron_expression);
  const [timezone, setTimezone] = useState(job.timezone);
  const [tags, setTags] = useState(job.tags.join(", "));
  const [maxRuntime, setMaxRuntime] = useState(job.max_runtime_seconds);
  const [retryCount, setRetryCount] = useState(job.retry_count);
  const [retryDelay, setRetryDelay] = useState(job.retry_delay_seconds);
  const [timeout, setTimeout] = useState(job.timeout_seconds);

  const [executions, setExecutions] = useState<JobExecution[]>([]);
  const [loadingExecutions, setLoadingExecutions] = useState(true);

  const [isSaving, setIsSaving] = useState(false);
  const [isTriggering, setIsTriggering] = useState(false);
  const [isTogglingStatus, setIsTogglingStatus] = useState(false);
  const [showDeleteDialog, setShowDeleteDialog] = useState(false);
  const [isDeleting, setIsDeleting] = useState(false);

  const hasChanges =
    name !== job.name ||
    description !== (job.description || "") ||
    cronExpression !== job.cron_expression ||
    timezone !== job.timezone ||
    tags !== job.tags.join(", ") ||
    maxRuntime !== job.max_runtime_seconds ||
    retryCount !== job.retry_count ||
    retryDelay !== job.retry_delay_seconds ||
    timeout !== job.timeout_seconds;

  useEffect(() => {
    loadExecutions();
  }, [job.id]);

  const loadExecutions = async () => {
    setLoadingExecutions(true);
    const result = await getJobExecutions(job.id, 20);
    if (result.data) {
      setExecutions(result.data);
    }
    setLoadingExecutions(false);
  };

  const handleSave = async () => {
    setIsSaving(true);
    const update: JobUpdate = {
      name,
      description: description || undefined,
      cron_expression: cronExpression,
      timezone,
      tags: tags
        ? tags
            .split(",")
            .map((t) => t.trim())
            .filter(Boolean)
        : [],
      max_runtime_seconds: maxRuntime,
      retry_count: retryCount,
      retry_delay_seconds: retryDelay,
      timeout_seconds: timeout,
    };

    const result = await updateJob(job.id, update);
    if (result.data) {
      onUpdate(result.data);
    }
    setIsSaving(false);
  };

  const handleTrigger = async () => {
    setIsTriggering(true);
    await triggerJob(job.id);
    await loadExecutions();
    setIsTriggering(false);
  };

  const handleToggleStatus = async () => {
    setIsTogglingStatus(true);
    const result =
      job.status === "enabled"
        ? await pauseJob(job.id)
        : await enableJob(job.id);
    if (result.data) {
      onUpdate(result.data);
    }
    setIsTogglingStatus(false);
  };

  const handleDelete = async () => {
    setIsDeleting(true);
    const result = await deleteJob(job.id);
    if (result.data?.success) {
      onDelete();
    }
    setIsDeleting(false);
    setShowDeleteDialog(false);
  };

  const handleCancelExecution = async (executionId: string) => {
    await cancelExecution(executionId);
    await loadExecutions();
  };

  const isValid =
    name.trim().length > 0 &&
    cronExpression.trim().length >= 9 &&
    cronExpression.split(" ").length >= 5;

  return (
    <div className="h-full flex flex-col">
      {/* Header */}
      <div className="flex items-center justify-between pb-4 border-b">
        <div className="flex items-center gap-4">
          <Button variant="ghost" size="icon" onClick={onBack}>
            <ArrowLeft className="h-4 w-4" />
          </Button>
          <div>
            <h2 className="text-lg font-semibold">{job.name}</h2>
            <div className="flex items-center gap-2 text-sm text-muted-foreground">
              <span className="capitalize">{job.job_type}</span>
              <span>·</span>
              <JobStatusBadge status={job.status} size="sm" />
            </div>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            onClick={handleTrigger}
            disabled={isTriggering}
          >
            {isTriggering ? (
              <Loader2 className="h-4 w-4 mr-2 animate-spin" />
            ) : (
              <Play className="h-4 w-4 mr-2" />
            )}
            Run Now
          </Button>
          <Button
            variant="outline"
            onClick={handleToggleStatus}
            disabled={isTogglingStatus}
          >
            {isTogglingStatus ? (
              <Loader2 className="h-4 w-4 mr-2 animate-spin" />
            ) : job.status === "enabled" ? (
              <Pause className="h-4 w-4 mr-2" />
            ) : (
              <Play className="h-4 w-4 mr-2" />
            )}
            {job.status === "enabled" ? "Pause" : "Enable"}
          </Button>
          <Button
            variant="outline"
            onClick={() => setShowDeleteDialog(true)}
            className="text-red-600 hover:text-red-700"
          >
            <Trash2 className="h-4 w-4" />
          </Button>
          <Button onClick={handleSave} disabled={!isValid || !hasChanges || isSaving}>
            {isSaving ? (
              <Loader2 className="h-4 w-4 mr-2 animate-spin" />
            ) : (
              <Save className="h-4 w-4 mr-2" />
            )}
            Save
          </Button>
        </div>
      </div>

      {/* Content */}
      <Tabs defaultValue="settings" className="flex-1 mt-4">
        <TabsList>
          <TabsTrigger value="settings" className="flex items-center gap-1">
            <Settings className="h-4 w-4" />
            Settings
          </TabsTrigger>
          <TabsTrigger value="schedule" className="flex items-center gap-1">
            <Clock className="h-4 w-4" />
            Schedule
          </TabsTrigger>
          <TabsTrigger value="history" className="flex items-center gap-1">
            <History className="h-4 w-4" />
            History
          </TabsTrigger>
        </TabsList>

        <ScrollArea className="flex-1 mt-4">
          <TabsContent value="settings" className="space-y-6 pr-4">
            {/* Name */}
            <div className="space-y-2">
              <Label htmlFor="job-name">Name</Label>
              <Input
                id="job-name"
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </div>

            {/* Description */}
            <div className="space-y-2">
              <Label htmlFor="job-description">Description</Label>
              <Textarea
                id="job-description"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                rows={3}
              />
            </div>

            {/* Tags */}
            <div className="space-y-2">
              <Label htmlFor="job-tags">Tags</Label>
              <Input
                id="job-tags"
                value={tags}
                onChange={(e) => setTags(e.target.value)}
                placeholder="Comma-separated tags"
              />
            </div>

            {/* Advanced Settings */}
            <div className="space-y-4 pt-4 border-t">
              <h3 className="font-medium">Advanced Settings</h3>

              <div className="grid grid-cols-2 gap-4">
                <div className="space-y-2">
                  <Label htmlFor="max-runtime">Max Runtime (seconds)</Label>
                  <Input
                    id="max-runtime"
                    type="number"
                    value={maxRuntime}
                    onChange={(e) => setMaxRuntime(parseInt(e.target.value) || 3600)}
                    min={1}
                    max={86400}
                  />
                </div>

                <div className="space-y-2">
                  <Label htmlFor="timeout">Timeout (seconds)</Label>
                  <Input
                    id="timeout"
                    type="number"
                    value={timeout}
                    onChange={(e) => setTimeout(parseInt(e.target.value) || 3600)}
                    min={1}
                    max={86400}
                  />
                </div>

                <div className="space-y-2">
                  <Label htmlFor="retry-count">Retry Count</Label>
                  <Input
                    id="retry-count"
                    type="number"
                    value={retryCount}
                    onChange={(e) => setRetryCount(parseInt(e.target.value) || 0)}
                    min={0}
                    max={10}
                  />
                </div>

                <div className="space-y-2">
                  <Label htmlFor="retry-delay">Retry Delay (seconds)</Label>
                  <Input
                    id="retry-delay"
                    type="number"
                    value={retryDelay}
                    onChange={(e) => setRetryDelay(parseInt(e.target.value) || 60)}
                    min={0}
                    max={3600}
                  />
                </div>
              </div>
            </div>
          </TabsContent>

          <TabsContent value="schedule" className="space-y-6 pr-4">
            <CronBuilder
              value={cronExpression}
              onChange={setCronExpression}
              timezone={timezone}
              onTimezoneChange={setTimezone}
            />
          </TabsContent>

          <TabsContent value="history" className="pr-4">
            {loadingExecutions ? (
              <div className="flex items-center justify-center py-8">
                <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
              </div>
            ) : (
              <ExecutionHistory
                executions={executions}
                onCancel={handleCancelExecution}
                onRefresh={loadExecutions}
              />
            )}
          </TabsContent>
        </ScrollArea>
      </Tabs>

      {/* Delete Confirmation */}
      <AlertDialog open={showDeleteDialog} onOpenChange={setShowDeleteDialog}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete Job</AlertDialogTitle>
            <AlertDialogDescription>
              Are you sure you want to delete "{job.name}"? This action cannot be
              undone. All execution history will be permanently deleted.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={isDeleting}>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={handleDelete}
              disabled={isDeleting}
              className="bg-red-600 hover:bg-red-700"
            >
              {isDeleting ? "Deleting..." : "Delete"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
