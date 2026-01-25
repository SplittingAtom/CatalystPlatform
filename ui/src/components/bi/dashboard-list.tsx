"use client";

import { DashboardCard } from "./dashboard-card";
import type { DashboardSummary } from "@/types/bi";

interface DashboardListProps {
  dashboards: DashboardSummary[];
  onSelect: (id: string) => void;
  onDelete: (id: string) => void;
  onDuplicate: (id: string) => void;
  onToggleVisibility?: (id: string, isPublic: boolean) => void;
}

export function DashboardList({
  dashboards,
  onSelect,
  onDelete,
  onDuplicate,
  onToggleVisibility,
}: DashboardListProps) {
  return (
    <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
      {dashboards.map((dashboard) => (
        <DashboardCard
          key={dashboard.id}
          dashboard={dashboard}
          onSelect={onSelect}
          onDelete={onDelete}
          onDuplicate={onDuplicate}
          onToggleVisibility={onToggleVisibility}
        />
      ))}
    </div>
  );
}
