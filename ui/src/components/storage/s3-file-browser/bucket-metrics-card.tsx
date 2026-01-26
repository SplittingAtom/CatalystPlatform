"use client";

import { Database, FileStack, HardDrive } from "lucide-react";
import { TierBadge } from "../tier-badge";
import type { BucketMetrics } from "@/types/storage";

interface BucketMetricsCardProps {
  metrics: BucketMetrics | undefined;
  isLoading?: boolean;
}

export function BucketMetricsCard({ metrics, isLoading }: BucketMetricsCardProps) {
  if (isLoading || !metrics) {
    return (
      <div className="grid grid-cols-3 gap-4 mb-4">
        {[1, 2, 3].map((i) => (
          <div
            key={i}
            className="border rounded-lg p-3 animate-pulse bg-muted/50"
          >
            <div className="h-4 w-20 bg-muted rounded mb-2" />
            <div className="h-6 w-16 bg-muted rounded" />
          </div>
        ))}
      </div>
    );
  }

  return (
    <div className="grid grid-cols-3 gap-4 mb-4">
      {/* Total Size */}
      <div className="border rounded-lg p-3">
        <div className="flex items-center gap-2 text-sm text-muted-foreground mb-1">
          <HardDrive className="h-4 w-4" />
          Total Size
        </div>
        <div className="text-xl font-semibold">
          {metrics.size.formatted}
        </div>
      </div>

      {/* Object Count */}
      <div className="border rounded-lg p-3">
        <div className="flex items-center gap-2 text-sm text-muted-foreground mb-1">
          <FileStack className="h-4 w-4" />
          Objects
        </div>
        <div className="text-xl font-semibold">
          {metrics.total_objects.toLocaleString()}
        </div>
      </div>

      {/* Tiers */}
      <div className="border rounded-lg p-3">
        <div className="flex items-center gap-2 text-sm text-muted-foreground mb-1">
          <Database className="h-4 w-4" />
          Tiers
        </div>
        <div className="flex flex-wrap gap-1 mt-1">
          {metrics.tiers.length > 0 ? (
            metrics.tiers.map((tier) => (
              <TierBadge key={tier} tier={tier} />
            ))
          ) : (
            <span className="text-sm text-muted-foreground">None</span>
          )}
        </div>
      </div>
    </div>
  );
}
