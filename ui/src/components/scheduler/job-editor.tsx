"use client";

import { useState, useEffect, useCallback } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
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
import { IngestionConfigForm } from "./ingestion-config-form";
import {
  ArrowLeft,
  Save,
  Play,
  Pause,
  Trash2,
  Settings,
  Sliders,
  Clock,
  History,
  Loader2,
} from "lucide-react";
import type { IngestionJobConfig } from "@/types/scheduler";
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
  const [jobConfig, setJobConfig] = useState<Record<string, unknown>>(job.config || {});

  const [executions, setExecutions] = useState<JobExecution[]>([]);
  const [loadingExecutions, setLoadingExecutions] = useState(true);

  const [isSaving, setIsSaving] = useState(false);
  const [isTriggering, setIsTriggering] = useState(false);
  const [isTogglingStatus, setIsTogglingStatus] = useState(false);
  const [showDeleteDialog, setShowDeleteDialog] = useState(false);
  const [isDeleting, setIsDeleting] = useState(false);

  // Check if config has changed
  const configChanged = JSON.stringify(jobConfig) !== JSON.stringify(job.config || {});

  const hasChanges =
    name !== job.name ||
    description !== (job.description || "") ||
    cronExpression !== job.cron_expression ||
    timezone !== job.timezone ||
    tags !== job.tags.join(", ") ||
    maxRuntime !== job.max_runtime_seconds ||
    retryCount !== job.retry_count ||
    retryDelay !== job.retry_delay_seconds ||
    timeout !== job.timeout_seconds ||
    configChanged;

  const loadExecutions = useCallback(async () => {
    setLoadingExecutions(true);
    const result = await getJobExecutions(job.id, 20);
    if (result.data) {
      setExecutions(result.data);
    }
    setLoadingExecutions(false);
  }, [job.id]);

  useEffect(() => {
    loadExecutions();
  }, [loadExecutions]);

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
      config: jobConfig,
    };

    const result = await updateJob(job.id, update);
    if (result.data) {
      onUpdate(result.data);
      // Update local config state to reflect saved value
      setJobConfig(result.data.config || {});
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
          <Button variant="ghost" size="icon" onClick={onBack} aria-label="Back to jobs">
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
          <TabsTrigger value="config" className="flex items-center gap-1">
            <Sliders className="h-4 w-4" />
            Configuration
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

          <TabsContent value="config" className="space-y-6 pr-4">
            {job.job_type === "ingestion" && (
              <IngestionConfigForm
                config={jobConfig as Partial<IngestionJobConfig>}
                onChange={(newConfig) => setJobConfig(newConfig as Record<string, unknown>)}
              />
            )}
            {job.job_type === "query" && (
              <div className="space-y-4">
                <div className="space-y-2">
                  <Label htmlFor="sql">SQL Query</Label>
                  <textarea
                    id="sql"
                    className="w-full h-48 p-3 font-mono text-sm border rounded-md bg-background"
                    value={(jobConfig.sql as string) || ""}
                    onChange={(e) => setJobConfig({ ...jobConfig, sql: e.target.value })}
                    placeholder="SELECT * FROM catalog.namespace.table LIMIT 100"
                  />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="query-target-table">Target Table (optional)</Label>
                  <Input
                    id="query-target-table"
                    value={(jobConfig.target_table as string) || ""}
                    onChange={(e) => setJobConfig({ ...jobConfig, target_table: e.target.value })}
                    placeholder="catalog.namespace.table"
                  />
                  <p className="text-xs text-muted-foreground">
                    Leave empty to execute query without saving results
                  </p>
                </div>
              </div>
            )}
            {job.job_type === "pipeline" && (
              <div className="space-y-4">
                <div className="space-y-2">
                  <Label htmlFor="source-table">Source Table</Label>
                  <Input
                    id="source-table"
                    value={(jobConfig.source_table as string) || ""}
                    onChange={(e) => setJobConfig({ ...jobConfig, source_table: e.target.value })}
                    placeholder="catalog.namespace.table"
                  />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="pipeline-target-table">Target Table (optional)</Label>
                  <Input
                    id="pipeline-target-table"
                    value={(jobConfig.target_table as string) || ""}
                    onChange={(e) => setJobConfig({ ...jobConfig, target_table: e.target.value })}
                    placeholder="catalog.namespace.table"
                  />
                </div>
                <div className="p-4 bg-muted rounded-md">
                  <p className="text-sm text-muted-foreground">
                    Pipeline operations can be configured in the Wrangling module.
                    Save the pipeline configuration and reference it here.
                  </p>
                </div>
              </div>
            )}
            {job.job_type === "script" && (
              <div className="space-y-4">
                <div className="space-y-2">
                  <Label htmlFor="script-language">Language</Label>
                  <Select
                    value={(jobConfig.language as string) || "sql"}
                    onValueChange={(value) => setJobConfig({ ...jobConfig, language: value })}
                  >
                    <SelectTrigger id="script-language">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="sql">SQL</SelectItem>
                      <SelectItem value="python">Python</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-2">
                  <Label htmlFor="script-code">Code</Label>
                  <textarea
                    id="script-code"
                    className="w-full h-64 p-3 font-mono text-sm border rounded-md bg-background"
                    value={(jobConfig.code as string) || ""}
                    onChange={(e) => setJobConfig({ ...jobConfig, code: e.target.value })}
                    placeholder={
                      (jobConfig.language as string) === "python"
                        ? "# Python script\nimport polars as pl\n\ndf = load_table('catalog.namespace.table')\nresult = df.filter(pl.col('status') == 'active')\nset_output('count', len(result))"
                        : "-- SQL script\nSELECT * FROM catalog.namespace.table;\nINSERT INTO target SELECT * FROM source;"
                    }
                  />
                </div>
              </div>
            )}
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
