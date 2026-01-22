"use client";

import { useState, useEffect } from "react";
import { ChevronDown, ChevronRight, BarChart3, Database } from "lucide-react";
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
  children: React.ReactNode;
}

function CollapsibleSection({
  title,
  icon: Icon,
  defaultOpen = true,
  storageKey,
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
    <div className="border-b border-border last:border-b-0">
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
      {isOpen && <div className="px-3 pb-3">{children}</div>}
    </div>
  );
}

// ============================================================================
// Bi Sidebar
// ============================================================================

export function BiSidebar() {
  return (
    <div className="h-full flex flex-col border-r border-border bg-muted/30">
      {/* Header */}
      <div className="px-3 py-2.5 border-b border-border">
        <h3 className="text-sm font-semibold">Components</h3>
      </div>

      {/* Collapsible Sections */}
      <div className="flex-1 overflow-auto">
        <CollapsibleSection
          title="Visualizations"
          icon={BarChart3}
          defaultOpen={true}
          storageKey="bi-sidebar-viz-open"
        >
          <VizPalette />
        </CollapsibleSection>

        <CollapsibleSection
          title="Saved SQL"
          icon={Database}
          defaultOpen={true}
          storageKey="bi-sidebar-sql-open"
        >
          <SqlPalette />
        </CollapsibleSection>
      </div>

      {/* Footer hint */}
      <div className="px-3 py-2 border-t border-border">
        <p className="text-[11px] text-muted-foreground">
          Drag visualizations to canvas, then drop SQL queries onto them
        </p>
      </div>
    </div>
  );
}
