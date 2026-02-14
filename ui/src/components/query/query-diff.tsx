"use client";

import { useMemo } from "react";
import { diffLines, Change } from "diff";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";

interface QueryDiffDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  queryA: { sql: string; executedAt: string } | null;
  queryB: { sql: string; executedAt: string } | null;
}

export function QueryDiffDialog({
  open,
  onOpenChange,
  queryA,
  queryB,
}: QueryDiffDialogProps) {
  const changes: Change[] = useMemo(() => {
    if (!queryA || !queryB) return [];
    return diffLines(queryA.sql, queryB.sql);
  }, [queryA, queryB]);

  function formatTime(dateStr: string) {
    return new Date(dateStr).toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[600px] max-h-[80vh]">
        <DialogHeader>
          <DialogTitle>Compare Queries</DialogTitle>
        </DialogHeader>

        {queryA && queryB && (
          <div className="space-y-3">
            <div className="flex gap-4 text-xs text-muted-foreground">
              <div className="flex items-center gap-1">
                <span className="w-3 h-3 rounded bg-red-500/20 border border-red-500/40" />
                Query A ({formatTime(queryA.executedAt)})
              </div>
              <div className="flex items-center gap-1">
                <span className="w-3 h-3 rounded bg-green-500/20 border border-green-500/40" />
                Query B ({formatTime(queryB.executedAt)})
              </div>
            </div>

            <div className="border rounded-lg overflow-auto max-h-[50vh]">
              <pre className="text-xs font-mono p-3 leading-5">
                {changes.map((change, i) => {
                  if (change.added) {
                    return (
                      <span
                        key={i}
                        className="bg-green-500/15 text-green-400 block"
                      >
                        {change.value
                          .split("\n")
                          .filter((l) => l || change.value.endsWith("\n"))
                          .map((line, j) => (
                            <span key={j} className="block">
                              + {line}
                            </span>
                          ))}
                      </span>
                    );
                  }
                  if (change.removed) {
                    return (
                      <span
                        key={i}
                        className="bg-red-500/15 text-red-400 block"
                      >
                        {change.value
                          .split("\n")
                          .filter((l) => l || change.value.endsWith("\n"))
                          .map((line, j) => (
                            <span key={j} className="block">
                              - {line}
                            </span>
                          ))}
                      </span>
                    );
                  }
                  return (
                    <span key={i} className="text-muted-foreground block">
                      {change.value
                        .split("\n")
                        .filter((l) => l || change.value.endsWith("\n"))
                        .map((line, j) => (
                          <span key={j} className="block">
                            {"  "}{line}
                          </span>
                        ))}
                    </span>
                  );
                })}
              </pre>
            </div>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
