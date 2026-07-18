import { cn } from "./lib/cn";

export interface SparklineProps {
  /** Series values, oldest → newest. */
  data: number[];
  width?: number;
  height?: number;
  /** Fixed max for the y-axis; defaults to the series max. */
  max?: number;
  className?: string;
  /** Stroke color; defaults to the primary token. */
  color?: string;
}

/**
 * Tiny inline-SVG sparkline for CPU/Memory history. Zero dependencies, uses
 * the design-token colors by default (stroke = --primary, fill fades out).
 */
export function Sparkline({ data, width = 96, height = 24, max, className, color }: SparklineProps) {
  if (!data.length) {
    return <span className={cn("inline-block text-muted-foreground text-xs", className)}>—</span>;
  }
  const hi = max ?? Math.max(...data, 1);
  const n = data.length;
  const stepX = n > 1 ? width / (n - 1) : width;
  const y = (v: number) => height - (Math.min(v, hi) / hi) * (height - 2) - 1;
  const points = data.map((v, i) => `${(i * stepX).toFixed(1)},${y(v).toFixed(1)}`);
  const line = points.map((p, i) => (i === 0 ? `M${p}` : `L${p}`)).join(" ");
  const area = `${line} L${width},${height} L0,${height} Z`;
  const stroke = color ?? "var(--primary)";

  return (
    <svg width={width} height={height} className={cn("overflow-visible", className)}
      viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" aria-hidden>
      <path d={area} fill={stroke} opacity={0.12} />
      <path d={line} fill="none" stroke={stroke} strokeWidth={1.5}
        strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  );
}
