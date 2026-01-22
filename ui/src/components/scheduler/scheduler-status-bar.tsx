"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Pause, Play, AlertTriangle } from "lucide-react";
import type { SchedulerState } from "@/types/scheduler";

interface SchedulerStatusBarProps {
  state: SchedulerState;
  onPause: (reason?: string) => Promise<void>;
  onResume: () => Promise<void>;
}

export function SchedulerStatusBar({
  state,
  onPause,
  onResume,
}: SchedulerStatusBarProps) {
  const [showPauseDialog, setShowPauseDialog] = useState(false);
  const [pauseReason, setPauseReason] = useState("");
  const [isLoading, setIsLoading] = useState(false);

  const handlePause = async () => {
    setIsLoading(true);
    try {
      await onPause(pauseReason || undefined);
      setShowPauseDialog(false);
      setPauseReason("");
    } finally {
      setIsLoading(false);
    }
  };

  const handleResume = async () => {
    setIsLoading(true);
    try {
      await onResume();
    } finally {
      setIsLoading(false);
    }
  };

  if (!state.is_paused) {
    return (
      <div className="flex items-center gap-2">
        <div className="flex items-center gap-2 text-sm text-green-600 dark:text-green-400">
          <span className="h-2 w-2 rounded-full bg-green-500 animate-pulse" />
          <span>Scheduler Active</span>
        </div>
        <Button
          variant="outline"
          size="sm"
          onClick={() => setShowPauseDialog(true)}
          disabled={isLoading}
        >
          <Pause className="h-4 w-4 mr-1" />
          Pause
        </Button>

        <Dialog open={showPauseDialog} onOpenChange={setShowPauseDialog}>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>Pause Scheduler</DialogTitle>
              <DialogDescription>
                Pausing the scheduler will stop all scheduled jobs from running.
                Manual triggers will still work.
              </DialogDescription>
            </DialogHeader>
            <div className="space-y-4">
              <div className="space-y-2">
                <label className="text-sm font-medium">
                  Reason (optional)
                </label>
                <Input
                  placeholder="e.g., Maintenance window"
                  value={pauseReason}
                  onChange={(e) => setPauseReason(e.target.value)}
                />
              </div>
            </div>
            <DialogFooter>
              <Button
                variant="outline"
                onClick={() => setShowPauseDialog(false)}
                disabled={isLoading}
              >
                Cancel
              </Button>
              <Button
                variant="destructive"
                onClick={handlePause}
                disabled={isLoading}
              >
                {isLoading ? "Pausing..." : "Pause Scheduler"}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      </div>
    );
  }

  return (
    <div className="flex items-center gap-4 px-4 py-2 bg-yellow-500/10 border border-yellow-500/30 rounded-lg">
      <AlertTriangle className="h-5 w-5 text-yellow-600 dark:text-yellow-400" />
      <div className="flex-1">
        <p className="text-sm font-medium text-yellow-700 dark:text-yellow-300">
          Scheduler Paused
        </p>
        {state.pause_reason && (
          <p className="text-xs text-yellow-600 dark:text-yellow-400">
            Reason: {state.pause_reason}
          </p>
        )}
        {state.paused_by_name && state.paused_at && (
          <p className="text-xs text-muted-foreground">
            Paused by {state.paused_by_name} at{" "}
            {new Date(state.paused_at).toLocaleString()}
          </p>
        )}
      </div>
      <Button
        size="sm"
        onClick={handleResume}
        disabled={isLoading}
        className="bg-green-600 hover:bg-green-700"
      >
        <Play className="h-4 w-4 mr-1" />
        {isLoading ? "Resuming..." : "Resume"}
      </Button>
    </div>
  );
}
