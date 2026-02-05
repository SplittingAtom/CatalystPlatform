"use client";

import { Hammer, Sparkles, Trophy, FlaskConical } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import type { StorageTier, BucketStatus } from "@/types/storage";

const TIER_ICONS: Record<StorageTier, React.ComponentType<{ className?: string }>> = {
  sandbox: FlaskConical,
  bronze: Hammer,
  silver: Sparkles,
  gold: Trophy,
};

const TIER_COLORS: Record<StorageTier, string> = {
  sandbox: "bg-purple-500/20 text-purple-700 dark:text-purple-400 border-purple-500/30",
  bronze: "bg-amber-500/20 text-amber-700 dark:text-amber-400 border-amber-500/30",
  silver: "bg-slate-400/20 text-slate-700 dark:text-slate-300 border-slate-400/30",
  gold: "bg-yellow-500/20 text-yellow-700 dark:text-yellow-400 border-yellow-500/30",
};

const STATUS_COLORS: Record<BucketStatus, string> = {
  active: "bg-green-500/20 text-green-700 dark:text-green-400 border-green-500/30",
  readonly: "bg-amber-500/20 text-amber-700 dark:text-amber-400 border-amber-500/30",
  disabled: "bg-gray-500/20 text-gray-700 dark:text-gray-400 border-gray-500/30",
  archive: "bg-blue-500/20 text-blue-700 dark:text-blue-400 border-blue-500/30",
};

interface TierBadgeProps {
  tier: StorageTier;
  showIcon?: boolean;
  className?: string;
}

export function TierBadge({ tier, showIcon = true, className = "" }: TierBadgeProps) {
  const Icon = TIER_ICONS[tier];
  return (
    <Badge
      variant="outline"
      className={`${TIER_COLORS[tier]} capitalize text-xs ${className}`}
      aria-label={`${tier} tier`}
    >
      {showIcon && Icon && <Icon className="h-3 w-3 mr-1" aria-hidden="true" />}
      {tier}
    </Badge>
  );
}

interface StatusBadgeProps {
  status: BucketStatus;
  className?: string;
}

export function StatusBadge({ status, className = "" }: StatusBadgeProps) {
  return (
    <Badge
      variant="outline"
      className={`${STATUS_COLORS[status]} capitalize text-xs ${className}`}
    >
      {status}
    </Badge>
  );
}
