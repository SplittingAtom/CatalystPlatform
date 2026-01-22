"use client";

/**
 * Engine Toggle
 * Toggle between Polars and Pandas wrangling engines
 * Only shown when both engines are enabled via feature flags
 */

import { useEffect } from "react";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { Badge } from "@/components/ui/badge";
import { Loader2 } from "lucide-react";
import { usePipeline } from "./context/pipeline-context";
import { useWranglingFlags } from "./hooks/use-wrangling-flags";
import { WranglingEngine } from "./types";

export function EngineToggle() {
  const { state, setEngine } = usePipeline();
  const {
    polarsEnabled,
    pandasEnabled,
    loading,
    showToggle,
    defaultEngine,
  } = useWranglingFlags();

  const hasOperations = state.nodes.length > 0;

  // Auto-set engine to the only available one if toggle is hidden
  useEffect(() => {
    if (!loading && !showToggle && defaultEngine) {
      // Only one engine is available, ensure it's selected
      if (state.engine !== defaultEngine && !state.sessionId) {
        setEngine(defaultEngine);
      }
    }
  }, [loading, showToggle, defaultEngine, state.engine, state.sessionId, setEngine]);

  const handleEngineChange = (value: string) => {
    if (value && (value === "polars" || value === "pandas")) {
      setEngine(value as WranglingEngine);
    }
  };

  // Loading state
  if (loading) {
    return (
      <div className="px-2 py-1.5 flex items-center gap-2 text-muted-foreground text-xs">
        <Loader2 className="h-3 w-3 animate-spin" />
        <span>Loading...</span>
      </div>
    );
  }

  // Neither engine available - show error
  if (!polarsEnabled && !pandasEnabled) {
    return (
      <div className="px-2 py-1.5">
        <Badge variant="destructive" className="text-xs">
          No engines available
        </Badge>
      </div>
    );
  }

  // Only one engine available - show badge instead of toggle
  if (!showToggle) {
    const engineName = polarsEnabled ? "Polars" : "Pandas";
    return (
      <div className="px-2 py-1.5">
        <Badge variant="secondary" className="text-xs">
          {engineName} Engine
        </Badge>
      </div>
    );
  }

  // Both engines available - show toggle
  const isDisabled = hasOperations;

  return (
    <TooltipProvider>
      <Tooltip>
        <TooltipTrigger asChild>
          <div className="px-2 py-1.5">
            <ToggleGroup
              type="single"
              value={state.engine}
              onValueChange={handleEngineChange}
              disabled={isDisabled}
              className="justify-start"
            >
              <ToggleGroupItem
                value="polars"
                aria-label="Use Polars engine"
                className="text-xs px-2 py-1 h-7 data-[state=on]:bg-primary data-[state=on]:text-primary-foreground"
              >
                Polars
              </ToggleGroupItem>
              <ToggleGroupItem
                value="pandas"
                aria-label="Use Pandas engine"
                className="text-xs px-2 py-1 h-7 data-[state=on]:bg-primary data-[state=on]:text-primary-foreground"
              >
                Pandas
              </ToggleGroupItem>
            </ToggleGroup>
          </div>
        </TooltipTrigger>
        <TooltipContent>
          {isDisabled
            ? "Clear operations to change engine"
            : "Select data processing engine"}
        </TooltipContent>
      </Tooltip>
    </TooltipProvider>
  );
}
