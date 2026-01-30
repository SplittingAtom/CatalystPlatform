"use client";

import { ChevronRight, Home, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { DrillHistoryEntry } from "@/types/bi";

interface DrillBreadcrumbProps {
  history: DrillHistoryEntry[];
  currentDashboardName: string;
  onNavigate: (index: number) => void;
  onClear: () => void;
}

export function DrillBreadcrumb({
  history,
  currentDashboardName,
  onNavigate,
  onClear,
}: DrillBreadcrumbProps) {
  if (history.length === 0) {
    return null;
  }

  return (
    <div className="flex items-center gap-1 px-4 py-2 bg-muted/50 border-b text-sm">
      <span className="text-muted-foreground mr-1">Drill path:</span>

      {/* Home/root */}
      <Button
        variant="ghost"
        size="sm"
        className="h-6 px-2 text-xs"
        onClick={() => onNavigate(-1)}
      >
        <Home className="h-3 w-3 mr-1" />
        Start
      </Button>

      {/* History entries */}
      {history.map((entry, index) => (
        <div key={`${entry.dashboard_id}-${entry.timestamp}`} className="flex items-center">
          <ChevronRight className="h-3 w-3 text-muted-foreground mx-1" />
          <Button
            variant="ghost"
            size="sm"
            className={cn(
              "h-6 px-2 text-xs",
              index === history.length - 1 && "font-medium"
            )}
            onClick={() => onNavigate(index)}
          >
            {entry.dashboard_name}
            {Object.keys(entry.filter_values).length > 0 && (
              <span className="ml-1 text-muted-foreground">
                ({Object.keys(entry.filter_values).length} filter
                {Object.keys(entry.filter_values).length !== 1 ? "s" : ""})
              </span>
            )}
          </Button>
        </div>
      ))}

      {/* Current dashboard indicator */}
      <ChevronRight className="h-3 w-3 text-muted-foreground mx-1" />
      <span className="text-xs font-medium text-primary">{currentDashboardName}</span>

      {/* Clear button */}
      <Button
        variant="ghost"
        size="sm"
        className="h-6 px-2 text-xs ml-auto text-muted-foreground hover:text-destructive"
        onClick={onClear}
      >
        <X className="h-3 w-3 mr-1" />
        Clear
      </Button>
    </div>
  );
}
