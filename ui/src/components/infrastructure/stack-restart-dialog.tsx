"use client";

import { useState, useMemo } from "react";
import {
  Loader2,
  AlertTriangle,
  RotateCw,
  CheckCircle2,
  XCircle,
  Clock,
  Shield,
} from "lucide-react";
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
import { ScrollArea } from "@/components/ui/scroll-area";
import { restartStack } from "@/lib/infrastructure-api";
import type {
  DockerStack,
  ContainerSummary,
  ContainerActionResult,
} from "@/types/infrastructure";

interface StackRestartDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  stack: DockerStack | null;
  containers: ContainerSummary[];
  onSuccess: () => void;
}

type RestartPhase = "confirm" | "restarting" | "complete";

export function StackRestartDialog({
  open,
  onOpenChange,
  stack,
  containers,
  onSuccess,
}: StackRestartDialogProps) {
  const [phase, setPhase] = useState<RestartPhase>("confirm");
  const [error, setError] = useState<string | null>(null);
  const [results, setResults] = useState<ContainerActionResult[]>([]);

  // Get containers for this stack
  const stackContainers = useMemo(
    () => containers.filter((c) => c.stack === stack?.name),
    [containers, stack?.name]
  );

  const handleRestart = async () => {
    if (!stack) return;

    setPhase("restarting");
    setError(null);
    setResults([]);

    try {
      const result = await restartStack(stack.name);

      if (result.error) {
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
        setPhase("confirm");
      } else if (result.data) {
        setResults(result.data.results);
        setPhase("complete");

        // Notify parent to refresh
        onSuccess();
      }
    } catch (err) {
      setError(String(err));
      setPhase("confirm");
    }
  };

  const handleClose = () => {
    if (phase === "restarting") return; // Can't close while restarting

    setPhase("confirm");
    setError(null);
    setResults([]);
    onOpenChange(false);
  };

  if (!stack) return null;

  const successCount = results.filter((r) => r.success).length;
  const failureCount = results.filter((r) => !r.success && r.action !== "skipped").length;
  const skippedCount = results.filter((r) => r.action === "skipped").length;

  return (
    <AlertDialog open={open} onOpenChange={handleClose}>
      <AlertDialogContent className="max-w-lg">
        <AlertDialogHeader>
          <AlertDialogTitle className="flex items-center gap-2">
            <RotateCw
              className={`h-5 w-5 ${phase === "restarting" ? "animate-spin text-primary" : ""}`}
            />
            Restart Stack: {stack.name}
          </AlertDialogTitle>
          <AlertDialogDescription>
            {phase === "confirm" &&
              `This will restart ${stackContainers.length} container${stackContainers.length !== 1 ? "s" : ""} sequentially.`}
            {phase === "restarting" && "Restarting containers..."}
            {phase === "complete" && "Restart operation complete."}
          </AlertDialogDescription>
        </AlertDialogHeader>

        <div className="py-2 space-y-3">
          {/* Confirmation phase: show container list */}
          {phase === "confirm" && (
            <>
              <div className="text-sm font-medium">
                Containers to restart:
              </div>
              <ScrollArea className="h-[200px] rounded-md border">
                <div className="p-2 space-y-1">
                  {stackContainers.map((container) => (
                    <div
                      key={container.id}
                      className="flex items-center justify-between p-2 rounded hover:bg-muted"
                    >
                      <div className="flex flex-col">
                        <span className="text-sm font-medium">
                          {container.name}
                        </span>
                        {container.service && (
                          <span className="text-xs text-muted-foreground">
                            Service: {container.service}
                          </span>
                        )}
                      </div>
                      <Badge variant="outline" className="text-xs">
                        {container.status}
                      </Badge>
                    </div>
                  ))}
                </div>
              </ScrollArea>

              <Alert>
                <AlertTriangle className="h-4 w-4" />
                <AlertDescription>
                  Services will be briefly unavailable during restart. Protected
                  containers (databases) will be skipped.
                </AlertDescription>
              </Alert>
            </>
          )}

          {/* Restarting phase: show progress */}
          {phase === "restarting" && (
            <div className="flex flex-col items-center justify-center py-8 space-y-4">
              <Loader2 className="h-12 w-12 animate-spin text-primary" />
              <div className="text-center">
                <p className="font-medium">Restarting containers...</p>
                <p className="text-sm text-muted-foreground">
                  This may take a minute. Please wait.
                </p>
              </div>
            </div>
          )}

          {/* Complete phase: show results */}
          {phase === "complete" && (
            <>
              <div className="flex items-center gap-4 text-sm">
                {successCount > 0 && (
                  <div className="flex items-center gap-1 text-green-600">
                    <CheckCircle2 className="h-4 w-4" />
                    {successCount} restarted
                  </div>
                )}
                {failureCount > 0 && (
                  <div className="flex items-center gap-1 text-red-600">
                    <XCircle className="h-4 w-4" />
                    {failureCount} failed
                  </div>
                )}
                {skippedCount > 0 && (
                  <div className="flex items-center gap-1 text-muted-foreground">
                    <Shield className="h-4 w-4" />
                    {skippedCount} skipped
                  </div>
                )}
              </div>

              <ScrollArea className="h-[200px] rounded-md border">
                <div className="p-2 space-y-1">
                  {results.map((result, index) => (
                    <div
                      key={index}
                      className="flex items-center justify-between p-2 rounded hover:bg-muted"
                    >
                      <div className="flex items-center gap-2">
                        {result.success ? (
                          <CheckCircle2 className="h-4 w-4 text-green-500" />
                        ) : result.action === "skipped" ? (
                          <Shield className="h-4 w-4 text-muted-foreground" />
                        ) : (
                          <XCircle className="h-4 w-4 text-red-500" />
                        )}
                        <div className="flex flex-col">
                          <span className="text-sm font-medium">
                            {result.container_name}
                          </span>
                          <span className="text-xs text-muted-foreground">
                            {result.message}
                          </span>
                        </div>
                      </div>
                      <Badge
                        variant={
                          result.success
                            ? "default"
                            : result.action === "skipped"
                              ? "secondary"
                              : "destructive"
                        }
                        className="text-xs"
                      >
                        {result.action}
                      </Badge>
                    </div>
                  ))}
                </div>
              </ScrollArea>
            </>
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
          {phase === "confirm" && (
            <>
              <Button variant="outline" onClick={handleClose}>
                Cancel
              </Button>
              <Button onClick={handleRestart}>
                <RotateCw className="h-4 w-4 mr-2" />
                Restart Stack
              </Button>
            </>
          )}
          {phase === "restarting" && (
            <Button variant="outline" disabled>
              <Loader2 className="h-4 w-4 mr-2 animate-spin" />
              Please wait...
            </Button>
          )}
          {phase === "complete" && (
            <Button onClick={handleClose}>Close</Button>
          )}
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
