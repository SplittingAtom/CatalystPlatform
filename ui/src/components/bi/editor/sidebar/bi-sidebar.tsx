"use client";

import { useState, useEffect } from "react";
import {
  ChevronDown,
  ChevronRight,
  BarChart3,
  Database,
  PanelLeftClose,
  PanelLeft,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { VizPalette } from "./viz-palette";
import { SqlPalette } from "./sql-palette";

// ============================================================================
// Collapsible Section
// ============================================================================

interface CollapsibleSectionProps {
  title: string;
  icon: React.ComponentType<{ className?: string }>;
  defaultOpen?: boolean;
  storageKey?: string;
  className?: string;
  contentClassName?: string;
  children: React.ReactNode;
}

function CollapsibleSection({
  title,
  icon: Icon,
  defaultOpen = true,
  storageKey,
  className,
  contentClassName,
  children,
}: CollapsibleSectionProps) {
  const [isOpen, setIsOpen] = useState(defaultOpen);

  // Persist collapse state
  useEffect(() => {
    if (storageKey) {
      const stored = localStorage.getItem(storageKey);
      if (stored !== null) {
        setIsOpen(stored === "true");
      }
    }
  }, [storageKey]);

  const handleToggle = () => {
    const newValue = !isOpen;
    setIsOpen(newValue);
    if (storageKey) {
      localStorage.setItem(storageKey, String(newValue));
    }
  };

  return (
    <div className={cn("border-b border-border last:border-b-0", className)}>
      <button
        onClick={handleToggle}
        className={cn(
          "w-full flex items-center gap-2 px-3 py-2.5",
          "hover:bg-accent/50 transition-colors",
          "text-sm font-medium"
        )}
      >
        {isOpen ? (
          <ChevronDown className="h-4 w-4 text-muted-foreground" />
        ) : (
          <ChevronRight className="h-4 w-4 text-muted-foreground" />
        )}
        <Icon className="h-4 w-4 text-muted-foreground" />
        <span>{title}</span>
      </button>
      {isOpen && (
        <div className={cn("px-3 pb-3", contentClassName)}>{children}</div>
      )}
    </div>
  );
}

// ============================================================================
// Collapsed Sidebar
// ============================================================================

interface CollapsedSidebarProps {
  onExpand: () => void;
}

function CollapsedSidebar({ onExpand }: CollapsedSidebarProps) {
  return (
    <div className="h-full flex flex-col items-center py-2 border-r border-border bg-muted/30">
      <Button
        variant="ghost"
        size="icon"
        onClick={onExpand}
        className="h-8 w-8"
        title="Expand sidebar"
        aria-label="Expand sidebar"
      >
        <PanelLeft className="h-4 w-4" />
      </Button>
      <div className="flex-1 flex flex-col items-center gap-2 mt-4">
        <div className="p-2 rounded-md hover:bg-accent/50" title="Visualizations">
          <BarChart3 className="h-4 w-4 text-muted-foreground" />
        </div>
        <div className="p-2 rounded-md hover:bg-accent/50" title="Saved SQL">
          <Database className="h-4 w-4 text-muted-foreground" />
        </div>
      </div>
    </div>
  );
}

// ============================================================================
// Bi Sidebar
// ============================================================================

interface BiSidebarProps {
  collapsed?: boolean;
  onToggleCollapse?: () => void;
}

export function BiSidebar({ collapsed = false, onToggleCollapse }: BiSidebarProps) {
  if (collapsed) {
    return <CollapsedSidebar onExpand={onToggleCollapse || (() => {})} />;
  }

  return (
    <div className="h-full flex flex-col border-r border-border bg-muted/30">
      {/* Header with collapse button */}
      <div className="px-3 py-2 border-b border-border flex-shrink-0 flex items-center justify-between">
        <h3 className="text-sm font-semibold">Components</h3>
        {onToggleCollapse && (
          <Button
            variant="ghost"
            size="icon"
            onClick={onToggleCollapse}
            className="h-7 w-7"
            title="Collapse sidebar"
            aria-label="Collapse sidebar"
          >
            <PanelLeftClose className="h-4 w-4" />
          </Button>
        )}
      </div>

      {/* Visualizations - fixed height section */}
      <CollapsibleSection
        title="Visualizations"
        icon={BarChart3}
        defaultOpen={true}
        storageKey="bi-sidebar-viz-open"
        className="flex-shrink-0"
      >
        <VizPalette />
      </CollapsibleSection>

      {/* Saved SQL - expands to fill remaining space */}
      <CollapsibleSection
        title="Saved SQL"
        icon={Database}
        defaultOpen={true}
        storageKey="bi-sidebar-sql-open"
        className="flex-1 flex flex-col min-h-0"
        contentClassName="flex-1 min-h-0 overflow-hidden"
      >
        <SqlPalette />
      </CollapsibleSection>

      {/* Footer hint */}
      <div className="px-3 py-2 border-t border-border flex-shrink-0">
        <p className="text-[11px] text-muted-foreground">
          Drag visualizations to canvas, then drop SQL queries onto them
        </p>
      </div>
    </div>
  );
}
