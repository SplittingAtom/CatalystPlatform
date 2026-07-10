"use client";

import { useEffect, useState } from "react";
import { Server } from "lucide-react";
import { getWorkspacesDashboard } from "@/lib/api/compute";
import type { ClusterDashboard, DashboardPoint } from "@/types/compute";

// ---------------------------------------------------------------------------
// Small utilities
// ---------------------------------------------------------------------------

function formatPercent(n: number | null | undefined): string {
  if (n === null || n === undefined || !isFinite(n)) return "—";
  return `${n.toFixed(1)}%`;
}

// Build an SVG path for a sparkline given a list of (t, v) points.
// Y is percent 0-100; we cap at 100 to avoid overflow into the adjacent tile.
function buildSparkPath(
  points: DashboardPoint[],
  width: number,
  height: number,
): string {
  if (points.length < 2) return "";
  const xs = points.map((_, i) => i);
  const minX = 0;
  const maxX = xs[xs.length - 1] || 1;
  const toX = (i: number) =>
    ((i - minX) / Math.max(1, maxX - minX)) * width;
  const toY = (v: number) => {
    const clamped = Math.max(0, Math.min(100, v));
    // Invert — 0% at bottom, 100% at top.
    return height - (clamped / 100) * height;
  };
  return points
    .map((p, i) => `${i === 0 ? "M" : "L"}${toX(i).toFixed(2)},${toY(p.v).toFixed(2)}`)
    .join(" ");
}

// ---------------------------------------------------------------------------
// Sparkline (SVG, accent-green to match retro dashboard aesthetic)
// ---------------------------------------------------------------------------

function Sparkline({ points }: { points: DashboardPoint[] }) {
  const width = 200;
  const height = 20;
  const path = buildSparkPath(points, width, height);
  // Area fill below the line — looks better than a bare line.
  const areaPath =
    path
      ? `${path} L${width},${height} L0,${height} Z`
      : "";
  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      preserveAspectRatio="none"
      className="w-full h-[20px] mt-2 overflow-visible"
    >
      {areaPath && (
        <path
          d={areaPath}
          fill="currentColor"
          className="text-green-500/15"
        />
      )}
      {path && (
        <path
          d={path}
          fill="none"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinecap="round"
          strokeLinejoin="round"
          className="text-green-500"
        />
      )}
    </svg>
  );
}

// ---------------------------------------------------------------------------
// Tile
// ---------------------------------------------------------------------------

interface TileProps {
  label: string;
  primary: React.ReactNode;
  secondary?: React.ReactNode;
  sparkline?: DashboardPoint[];
  icon?: React.ReactNode;
  highlightClass?: string;
}

function Tile({ label, primary, secondary, sparkline, icon, highlightClass }: TileProps) {
  return (
    <div className="relative border rounded-md px-4 py-3 bg-white text-black overflow-hidden">
      {/* Subtle honeycomb texture — matches the rest of the dashboard aesthetic */}
      <div
        className="absolute inset-0 opacity-[0.04] pointer-events-none"
        style={{
          backgroundImage:
            "radial-gradient(circle at 1px 1px, currentColor 1px, transparent 0)",
          backgroundSize: "14px 14px",
        }}
      />
      <div className="relative">
        <div className="flex items-center gap-1.5 text-[10px] tracking-widest uppercase text-muted-foreground">
          {icon}
          <span>{label}</span>
        </div>
        <div className="mt-1 text-3xl font-mono font-light tracking-tight">
          {primary}
        </div>
        {secondary !== undefined && (
          <div
            className={`text-[11px] font-mono tracking-wide mt-0.5 ${
              highlightClass ?? "text-muted-foreground"
            }`}
          >
            {secondary}
          </div>
        )}
        {sparkline && sparkline.length > 0 && <Sparkline points={sparkline} />}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Dashboard
// ---------------------------------------------------------------------------

export function WorkspacesDashboard() {
  const [data, setData] = useState<ClusterDashboard | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      const r = await getWorkspacesDashboard();
      if (!cancelled && r.data) setData(r.data);
    }
    load();
    const interval = setInterval(load, 15_000);
    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, []);

  // Render a skeleton of the same height so the grid doesn't shift when data
  // arrives. Four placeholder tiles with em-dashes.
  if (!data) {
    return (
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3 mb-4">
        {[0, 1, 2, 3].map((i) => (
          <Tile key={i} label="Loading" primary="—" />
        ))}
      </div>
    );
  }

  const nodesHealthy = data.nodes.total > 0 && data.nodes.ready === data.nodes.total;
  const nodesStatus = nodesHealthy
    ? "All nominal"
    : data.nodes.total === 0
      ? "No nodes visible"
      : `${data.nodes.total - data.nodes.ready} unready`;
  const nodesClass = nodesHealthy
    ? "text-green-600 dark:text-green-400"
    : "text-amber-600 dark:text-amber-400";

  return (
    <div className="grid grid-cols-2 md:grid-cols-4 gap-3 mb-4">
      <Tile
        label="Nodes online"
        icon={<Server className="h-3 w-3" />}
        primary={`${data.nodes.ready}/${data.nodes.total}`}
        secondary={nodesStatus.toUpperCase()}
        highlightClass={nodesClass}
      />

      <Tile
        label="CPU allocation"
        primary={formatPercent(data.cpu.percent)}
        secondary={`${data.cpu.used.toFixed(1)} / ${data.cpu.total.toFixed(0)} ${data.cpu.unit}`}
        sparkline={data.cpu.history}
      />

      <Tile
        label="Memory allocation"
        primary={formatPercent(data.memory.percent)}
        secondary={`${data.memory.used.toFixed(1)} / ${data.memory.total.toFixed(1)} ${data.memory.unit}`}
        sparkline={data.memory.history}
      />

      <Tile
        label="Persistent volumes"
        primary={String(data.workspaces.pv_count)}
        secondary={
          data.workspaces.pv_count === 0
            ? "NONE PROVISIONED"
            : `${data.workspaces.pv_provisioned_gib.toFixed(1)} GiB PROVISIONED`
        }
      />
    </div>
  );
}
