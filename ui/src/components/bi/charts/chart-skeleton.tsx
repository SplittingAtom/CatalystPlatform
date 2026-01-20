"use client";

import { Skeleton } from "@/components/ui/skeleton";
import type { ChartType } from "@/types/bi";

interface ChartSkeletonProps {
  type?: ChartType;
}

export function ChartSkeleton({ type = "bar" }: ChartSkeletonProps) {
  // KPI skeleton
  if (type === "kpi") {
    return (
      <div className="h-full flex flex-col items-center justify-center gap-2">
        <Skeleton className="h-10 w-32" />
        <Skeleton className="h-4 w-24" />
      </div>
    );
  }

  // Table skeleton
  if (type === "table") {
    return (
      <div className="h-full p-2 space-y-2">
        <div className="flex gap-2">
          <Skeleton className="h-4 flex-1" />
          <Skeleton className="h-4 flex-1" />
          <Skeleton className="h-4 flex-1" />
        </div>
        {Array.from({ length: 5 }).map((_, i) => (
          <div key={i} className="flex gap-2">
            <Skeleton className="h-4 flex-1" />
            <Skeleton className="h-4 flex-1" />
            <Skeleton className="h-4 flex-1" />
          </div>
        ))}
      </div>
    );
  }

  // Pie/Donut skeleton
  if (type === "pie" || type === "donut") {
    return (
      <div className="h-full flex items-center justify-center">
        <Skeleton className="h-32 w-32 rounded-full" />
      </div>
    );
  }

  // Gauge skeleton
  if (type === "gauge") {
    return (
      <div className="h-full flex items-center justify-center">
        <Skeleton className="h-24 w-24 rounded-full" />
      </div>
    );
  }

  // Default bar/line/area skeleton
  return (
    <div className="h-full flex items-end justify-center gap-2 p-4">
      <Skeleton className="w-8 h-[60%]" />
      <Skeleton className="w-8 h-[80%]" />
      <Skeleton className="w-8 h-[45%]" />
      <Skeleton className="w-8 h-[70%]" />
      <Skeleton className="w-8 h-[55%]" />
      <Skeleton className="w-8 h-[85%]" />
      <Skeleton className="w-8 h-[40%]" />
    </div>
  );
}
