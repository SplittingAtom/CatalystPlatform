import { Hammer, Sparkles, Trophy, FlaskConical } from "lucide-react";

const TIER_CONFIG = {
  bronze: {
    icon: Hammer,
    label: "Bronze",
    className: "text-amber-500",
  },
  silver: {
    icon: Sparkles,
    label: "Silver",
    className: "text-slate-400",
  },
  gold: {
    icon: Trophy,
    label: "Gold",
    className: "text-yellow-500",
  },
  sandbox: {
    icon: FlaskConical,
    label: "Sandbox",
    className: "text-purple-500",
  },
} as const;

type TierName = keyof typeof TIER_CONFIG;

interface TierIconProps {
  tier?: string;
  className?: string;
  size?: "sm" | "md";
  showLabel?: boolean;
}

export function TierIcon({ tier, className, size = "sm", showLabel = false }: TierIconProps) {
  const normalizedTier = tier?.toLowerCase() as TierName | undefined;
  const config = normalizedTier && TIER_CONFIG[normalizedTier]
    ? TIER_CONFIG[normalizedTier]
    : TIER_CONFIG.bronze;

  const Icon = config.icon;
  const iconSize = size === "sm" ? "h-4 w-4" : "h-5 w-5";

  return (
    <span className={`inline-flex items-center gap-1 ${className || ""}`}>
      <Icon className={`${iconSize} ${config.className}`} aria-hidden="true" />
      {showLabel ? (
        <span className={`text-xs ${config.className}`}>{config.label}</span>
      ) : (
        <span className="sr-only">{config.label} tier</span>
      )}
    </span>
  );
}

export function getTierLabel(tier?: string): string {
  const normalizedTier = tier?.toLowerCase() as TierName | undefined;
  return normalizedTier && TIER_CONFIG[normalizedTier]
    ? TIER_CONFIG[normalizedTier].label
    : "Bronze";
}
