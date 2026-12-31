"use client";

import { useCallback, useEffect, useState } from "react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { HardDrive, Loader2 } from "lucide-react";
import { getBackupStatus, startBackup } from "@/lib/api/databases";
import type { BackupRunStatus, BackupStatusResponse } from "@/types/databases";

const POLL_MS = 5000;

const STATUS: Record<BackupRunStatus, { label: string; className: string }> = {
  running: { label: "Running", className: "bg-blue-500/10 text-blue-600 border-blue-500/20" },
  succeeded: { label: "Succeeded", className: "bg-green-500/10 text-green-600 border-green-500/20" },
  failed: { label: "Failed", className: "bg-red-500/10 text-red-600 border-red-500/20" },
};

const formatDate = (value: string | null) =>
  value ? new Date(value).toLocaleString() : "—";

/** "40 2 * * *" as "Every day at 02:40"; any other schedule as written. */
function describeSchedule(schedule: string | null): string {
  const daily = schedule?.match(/^(\d{1,2}) (\d{1,2}) \* \* \*$/);
  if (!daily) return `Schedule: ${schedule ?? "none"}`;
  return `Every day at ${daily[2].padStart(2, "0")}:${daily[1].padStart(2, "0")}`;
}

/** The nightly backup job: its schedule, its recent runs, and a way to start it. */
export function BackupCard() {
  const [status, setStatus] = useState<BackupStatusResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);

  const load = useCallback(async () => {
    const result = await getBackupStatus();
    if (result.data) {
      setStatus(result.data);
      setError(null);
    } else {
      setError(result.error ?? "Backups could not be loaded");
    }
  }, []);

  useEffect(() => {
    const first = async () => {
      await load();
    };
    first();
  }, [load]);

  const running = status?.runs.some((run) => run.status === "running") ?? false;

  useEffect(() => {
    if (!running) return;
    const timer = setInterval(load, POLL_MS);
    return () => clearInterval(timer);
  }, [running, load]);

  const handleStart = async () => {
    setStarting(true);
    const result = await startBackup();
    if (!result.error) await load();
    else setError(result.error);
    setStarting(false);
  };

  return (
    <div className="space-y-4 rounded-md border p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h4 className="flex items-center gap-2 font-medium">
            <HardDrive className="h-4 w-4" />
            Backups
          </h4>
          {status?.available && (
            <p className="text-sm text-muted-foreground">
              {describeSchedule(status.schedule)}
              {status.time_zone ? ` (${status.time_zone})` : ""}
              {status.suspended ? ", paused" : ""}. Last success:{" "}
              {formatDate(status.last_success_at)}. Each run covers all databases.
            </p>
          )}
          {status && !status.available && (
            <p className="text-sm text-muted-foreground">
              {status.reason ?? "Backups are not available on this installation"}.
            </p>
          )}
        </div>
        {status?.available && (
          <Button size="sm" variant="outline" onClick={handleStart} disabled={starting || running}>
            {(starting || running) && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            {running ? "Backup running" : "Back up now"}
          </Button>
        )}
      </div>

      {error && (
        <Alert variant="destructive">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      {status?.available && status.runs.length > 0 && (
        <div className="overflow-x-auto rounded-md border">
          <Table className="min-w-[500px]">
            <TableHeader>
              <TableRow>
                <TableHead>Started</TableHead>
                <TableHead>Finished</TableHead>
                <TableHead>Started by</TableHead>
                <TableHead>Result</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {status.runs.map((run) => (
                <TableRow key={run.name}>
                  <TableCell>{formatDate(run.started_at)}</TableCell>
                  <TableCell>{formatDate(run.finished_at)}</TableCell>
                  <TableCell>{run.manual ? "A person" : "Schedule"}</TableCell>
                  <TableCell>
                    <Badge className={STATUS[run.status].className}>
                      {STATUS[run.status].label}
                    </Badge>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}

      {status?.available && (
        <p className="text-xs text-muted-foreground">
          Restoring is done by an administrator on the cluster, following the database backup guide.
        </p>
      )}
    </div>
  );
}
