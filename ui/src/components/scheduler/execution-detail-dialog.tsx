"use client";

import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ExecutionStatusBadge } from "./job-status-badge";
import { Clock, Calendar, User, AlertCircle, FileText, Code } from "lucide-react";
import type { JobExecution } from "@/types/scheduler";

interface ExecutionDetailDialogProps {
  execution: JobExecution | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export function ExecutionDetailDialog({
  execution,
  open,
  onOpenChange,
}: ExecutionDetailDialogProps) {
  if (!execution) return null;

  const formatDate = (dateString: string | null) => {
    if (!dateString) return "-";
    return new Date(dateString).toLocaleString();
  };

  const formatDuration = (ms: number | null) => {
    if (ms === null) return "-";
    if (ms < 1000) return `${ms}ms`;
    if (ms < 60000) return `${(ms / 1000).toFixed(2)}s`;
    const minutes = Math.floor(ms / 60000);
    const seconds = ((ms % 60000) / 1000).toFixed(0);
    return `${minutes}m ${seconds}s`;
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            Execution Details
            <ExecutionStatusBadge status={execution.status} />
          </DialogTitle>
        </DialogHeader>

        <Tabs defaultValue="details" className="w-full">
          <TabsList>
            <TabsTrigger value="details" className="flex items-center gap-1">
              <FileText className="h-4 w-4" />
              Details
            </TabsTrigger>
            <TabsTrigger value="output" className="flex items-center gap-1">
              <Code className="h-4 w-4" />
              Output
            </TabsTrigger>
            {execution.logs && (
              <TabsTrigger value="logs" className="flex items-center gap-1">
                <FileText className="h-4 w-4" />
                Logs
              </TabsTrigger>
            )}
          </TabsList>

          <TabsContent value="details" className="space-y-4 mt-4">
            {/* Job Info */}
            {execution.job_name && (
              <div className="flex items-center gap-2">
                <span className="text-sm font-medium text-muted-foreground w-24">
                  Job:
                </span>
                <span className="font-medium">{execution.job_name}</span>
              </div>
            )}

            {/* Trigger Info */}
            <div className="flex items-center gap-2">
              <span className="text-sm font-medium text-muted-foreground w-24">
                Trigger:
              </span>
              <span className="capitalize">{execution.trigger_type}</span>
            </div>

            {/* Triggered By */}
            {execution.triggered_by_name && (
              <div className="flex items-center gap-2">
                <span className="text-sm font-medium text-muted-foreground w-24">
                  <User className="h-4 w-4 inline mr-1" />
                  By:
                </span>
                <span>{execution.triggered_by_name}</span>
              </div>
            )}

            {/* Timing */}
            <div className="grid grid-cols-2 gap-4 p-4 bg-muted/30 rounded-lg">
              <div>
                <div className="flex items-center gap-1 text-sm text-muted-foreground mb-1">
                  <Calendar className="h-4 w-4" />
                  Created
                </div>
                <span className="text-sm">{formatDate(execution.created_at)}</span>
              </div>
              <div>
                <div className="flex items-center gap-1 text-sm text-muted-foreground mb-1">
                  <Calendar className="h-4 w-4" />
                  Started
                </div>
                <span className="text-sm">{formatDate(execution.started_at)}</span>
              </div>
              <div>
                <div className="flex items-center gap-1 text-sm text-muted-foreground mb-1">
                  <Calendar className="h-4 w-4" />
                  Completed
                </div>
                <span className="text-sm">{formatDate(execution.completed_at)}</span>
              </div>
              <div>
                <div className="flex items-center gap-1 text-sm text-muted-foreground mb-1">
                  <Clock className="h-4 w-4" />
                  Duration
                </div>
                <span className="text-sm font-mono">
                  {formatDuration(execution.duration_ms)}
                </span>
              </div>
            </div>

            {/* Retry Info */}
            {execution.retry_attempt > 0 && (
              <div className="flex items-center gap-2">
                <span className="text-sm font-medium text-muted-foreground w-24">
                  Retry:
                </span>
                <span>Attempt #{execution.retry_attempt}</span>
              </div>
            )}

            {/* Error Message */}
            {execution.error_message && (
              <div className="p-4 bg-red-500/10 border border-red-500/30 rounded-lg">
                <div className="flex items-center gap-2 text-red-600 dark:text-red-400 mb-2">
                  <AlertCircle className="h-4 w-4" />
                  <span className="font-medium">Error</span>
                </div>
                <pre className="text-sm text-red-600 dark:text-red-400 whitespace-pre-wrap">
                  {execution.error_message}
                </pre>
              </div>
            )}
          </TabsContent>

          <TabsContent value="output" className="mt-4">
            <ScrollArea className="h-[300px] rounded-md border bg-muted/30 p-4">
              <pre className="text-sm font-mono whitespace-pre-wrap">
                {JSON.stringify(execution.output, null, 2)}
              </pre>
            </ScrollArea>
          </TabsContent>

          {execution.logs && (
            <TabsContent value="logs" className="mt-4">
              <ScrollArea className="h-[300px] rounded-md border bg-black p-4">
                <pre className="text-sm font-mono text-green-400 whitespace-pre-wrap">
                  {execution.logs}
                </pre>
              </ScrollArea>
            </TabsContent>
          )}
        </Tabs>
      </DialogContent>
    </Dialog>
  );
}
