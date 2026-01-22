"use client";

import { useEffect, useState } from "react";
import { Clock, AlertCircle } from "lucide-react";
import { getCronNextRuns } from "@/lib/scheduler-api";
import { cn } from "@/lib/utils";

interface CronPreviewProps {
  expression: string;
  timezone?: string;
  count?: number;
  className?: string;
}

export function CronPreview({
  expression,
  timezone = "UTC",
  count = 5,
  className,
}: CronPreviewProps) {
  const [nextRuns, setNextRuns] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!expression || expression.trim().length < 9) {
      setNextRuns([]);
      setError(null);
      return;
    }

    const fetchNextRuns = async () => {
      setLoading(true);
      setError(null);

      const result = await getCronNextRuns(expression, timezone, count);

      if (result.error) {
        setError(result.error);
        setNextRuns([]);
      } else if (result.data) {
        setNextRuns(result.data.next_runs);
      }

      setLoading(false);
    };

    const debounceTimer = setTimeout(fetchNextRuns, 300);
    return () => clearTimeout(debounceTimer);
  }, [expression, timezone, count]);

  const formatDate = (dateString: string) => {
    const date = new Date(dateString);
    return date.toLocaleString(undefined, {
      weekday: "short",
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      timeZoneName: "short",
    });
  };

  if (!expression || expression.trim().length < 9) {
    return null;
  }

  return (
    <div className={cn("rounded-lg border bg-muted/30 p-3", className)}>
      <div className="flex items-center gap-2 mb-2 text-sm font-medium text-muted-foreground">
        <Clock className="h-4 w-4" />
        <span>Next scheduled runs</span>
      </div>

      {loading && (
        <div className="text-sm text-muted-foreground animate-pulse">
          Calculating...
        </div>
      )}

      {error && (
        <div className="flex items-center gap-2 text-sm text-red-600 dark:text-red-400">
          <AlertCircle className="h-4 w-4" />
          <span>{error}</span>
        </div>
      )}

      {!loading && !error && nextRuns.length > 0 && (
        <ul className="space-y-1">
          {nextRuns.map((run, index) => (
            <li
              key={index}
              className="text-sm text-foreground flex items-center gap-2"
            >
              <span className="text-muted-foreground w-4">{index + 1}.</span>
              {formatDate(run)}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
