"use client";

import { useMemo } from "react";
import type { SparklineBar } from "@/types/health-monitor";

interface UptimeSparklineProps {
  bars: SparklineBar[];
}

const BAR_COLORS: Record<string, string> = {
  pass: "bg-green-500",
  fail: "bg-red-500",
  mixed: "bg-yellow-400",
  no_data: "bg-muted-foreground/20",
};

function formatBucketTime(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function UptimeSparkline({ bars }: UptimeSparklineProps) {
  const sortedBars = useMemo(
    () =>
      [...bars].sort(
        (a, b) =>
          new Date(a.bucket_start).getTime() -
          new Date(b.bucket_start).getTime()
      ),
    [bars]
  );

  return (
    <div className="w-full">
      <div className="flex items-end gap-[1px]" style={{ height: 28 }}>
        {sortedBars.map((bar, i) => (
          <div
            key={i}
            className={`flex-1 min-w-[2px] max-w-[5px] rounded-[1px] ${BAR_COLORS[bar.status] || BAR_COLORS.no_data} transition-opacity hover:opacity-80 cursor-default`}
            style={{ height: "100%" }}
            title={`${formatBucketTime(bar.bucket_start)}\n${
              bar.status === "no_data"
                ? "No data"
                : `Pass: ${bar.pass_count}, Fail: ${bar.fail_count}`
            }`}
          />
        ))}
      </div>
      <div className="flex justify-between mt-1">
        <span className="text-[10px] text-muted-foreground">48h ago</span>
        <span className="text-[10px] text-muted-foreground">Now</span>
      </div>
    </div>
  );
}
