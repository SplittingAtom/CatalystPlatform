"use client";

import { useState } from "react";
import { Loader2, AlertTriangle, Play, Square, RotateCw } from "lucide-react";
import {
  AlertDialog,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import {
  startContainer,
  stopContainer,
  restartContainer,
} from "@/lib/infrastructure-api";
import type { ContainerSummary, ContainerAction } from "@/types/infrastructure";

interface ContainerActionDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  container: ContainerSummary | null;
  action: ContainerAction;
  onSuccess: () => void;
}

const actionConfig: Record<
  ContainerAction,
  {
    icon: typeof Play;
    title: string;
    description: (name: string) => string;
    buttonText: string;
    variant: "default" | "destructive";
    showWarning: boolean;
  }
> = {
  start: {
    icon: Play,
    title: "Start Container",
    description: (name) => `Start the container "${name}"?`,
    buttonText: "Start",
    variant: "default",
    showWarning: false,
  },
  stop: {
    icon: Square,
    title: "Stop Container",
    description: (name) => `Stop the container "${name}"?`,
    buttonText: "Stop",
    variant: "destructive",
    showWarning: true,
  },
  restart: {
    icon: RotateCw,
    title: "Restart Container",
    description: (name) => `Restart the container "${name}"?`,
    buttonText: "Restart",
    variant: "default",
    showWarning: true,
  },
};

export function ContainerActionDialog({
  open,
  onOpenChange,
  container,
  action,
  onSuccess,
}: ContainerActionDialogProps) {
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const config = actionConfig[action];
  const Icon = config.icon;

  const handleAction = async () => {
    if (!container) return;

    setIsLoading(true);
    setError(null);

    try {
      let result;
      switch (action) {
        case "start":
          result = await startContainer(container.id);
          break;
        case "stop":
          result = await stopContainer(container.id);
          break;
        case "restart":
          result = await restartContainer(container.id);
          break;
      }

      if (result.error) {
        // Parse error message if it's JSON
        try {
          const parsed = JSON.parse(result.error);
          if (parsed.retry_after) {
            setError(`Rate limit exceeded. Please wait ${parsed.retry_after} seconds.`);
          } else if (typeof parsed.detail === "string") {
            setError(parsed.detail);
          } else {
            setError("Operation failed. Please try again.");
          }
        } catch {
          // Avoid showing raw error to prevent information leakage
          setError("Operation failed. Please try again.");
        }
      } else {
        onSuccess();
        onOpenChange(false);
      }
    } finally {
      setIsLoading(false);
    }
  };

  const handleClose = () => {
    if (!isLoading) {
      setError(null);
      onOpenChange(false);
    }
  };

  if (!container) return null;

  return (
    <AlertDialog open={open} onOpenChange={handleClose}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle className="flex items-center gap-2">
            <Icon
              className={`h-5 w-5 ${config.variant === "destructive" ? "text-destructive" : "text-primary"}`}
            />
            {config.title}
          </AlertDialogTitle>
          <AlertDialogDescription>
            {config.description(container.name)}
          </AlertDialogDescription>
        </AlertDialogHeader>

        <div className="py-2 space-y-3">
          {/* Container info */}
          <div className="flex flex-col gap-1 p-3 bg-muted rounded-md">
            <div className="flex items-center justify-between">
              <span className="text-sm font-medium">{container.name}</span>
              <Badge variant="outline" className="text-xs">
                {container.status}
              </Badge>
            </div>
            {container.stack && (
              <span className="text-xs text-muted-foreground">
                Stack: {container.stack}
                {container.service && ` / ${container.service}`}
              </span>
            )}
          </div>

          {/* Warning for stop/restart */}
          {config.showWarning && (
            <Alert>
              <AlertTriangle className="h-4 w-4" />
              <AlertDescription>
                {action === "stop"
                  ? "Stopping this container will interrupt any running processes. It can be started again later."
                  : "Restarting will briefly interrupt service availability."}
              </AlertDescription>
            </Alert>
          )}

          {/* Error display */}
          {error && (
            <Alert variant="destructive">
              <AlertTriangle className="h-4 w-4" />
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}
        </div>

        <AlertDialogFooter>
          <Button variant="outline" onClick={handleClose} disabled={isLoading}>
            Cancel
          </Button>
          <Button
            variant={config.variant}
            onClick={handleAction}
            disabled={isLoading}
          >
            {isLoading && <Loader2 className="h-4 w-4 mr-1 animate-spin" />}
            {config.buttonText}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
