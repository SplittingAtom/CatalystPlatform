"use client";

import { ZoomIn, ZoomOut, Maximize2, RotateCcw, LayoutGrid, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Separator } from "@/components/ui/separator";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";

interface CanvasToolbarProps {
  zoom: number;
  onZoomIn: () => void;
  onZoomOut: () => void;
  onFitAll: () => void;
  onResetCanvas: () => void;
  onAutoLayout: () => void;
  tableCount: number;
  joinCount: number;
}

export function CanvasToolbar({
  zoom,
  onZoomIn,
  onZoomOut,
  onFitAll,
  onResetCanvas,
  onAutoLayout,
  tableCount,
  joinCount,
}: CanvasToolbarProps) {
  return (
    <TooltipProvider>
      <div className="flex items-center gap-2 p-2 bg-muted/50 rounded-lg">
        {/* Zoom controls */}
        <div className="flex items-center gap-1">
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                variant="ghost"
                size="icon"
                className="h-7 w-7"
                onClick={onZoomOut}
                disabled={zoom <= 50}
                aria-label="Zoom out"
              >
                <ZoomOut className="h-4 w-4" />
              </Button>
            </TooltipTrigger>
            <TooltipContent>Zoom out</TooltipContent>
          </Tooltip>
          <Badge variant="outline" className="px-2 py-0.5 min-w-[50px] justify-center text-xs">
            {zoom}%
          </Badge>
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                variant="ghost"
                size="icon"
                className="h-7 w-7"
                onClick={onZoomIn}
                disabled={zoom >= 200}
                aria-label="Zoom in"
              >
                <ZoomIn className="h-4 w-4" />
              </Button>
            </TooltipTrigger>
            <TooltipContent>Zoom in</TooltipContent>
          </Tooltip>
        </div>

        <Separator orientation="vertical" className="h-5" />

        {/* View controls */}
        <div className="flex items-center gap-1">
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                variant="ghost"
                size="icon"
                className="h-7 w-7"
                onClick={onFitAll}
                disabled={tableCount === 0}
                aria-label="Fit all tables in view"
              >
                <Maximize2 className="h-4 w-4" />
              </Button>
            </TooltipTrigger>
            <TooltipContent>Fit all tables in view</TooltipContent>
          </Tooltip>
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                variant="ghost"
                size="icon"
                className="h-7 w-7"
                onClick={onAutoLayout}
                disabled={tableCount === 0}
                aria-label="Auto-arrange tables"
              >
                <LayoutGrid className="h-4 w-4" />
              </Button>
            </TooltipTrigger>
            <TooltipContent>Auto-arrange tables</TooltipContent>
          </Tooltip>
        </div>

        <Separator orientation="vertical" className="h-5" />

        {/* Reset */}
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              variant="ghost"
              size="icon"
              className="h-7 w-7 text-destructive hover:text-destructive"
              onClick={onResetCanvas}
              disabled={tableCount === 0}
              aria-label="Clear canvas"
            >
              <Trash2 className="h-4 w-4" />
            </Button>
          </TooltipTrigger>
          <TooltipContent>Clear canvas</TooltipContent>
        </Tooltip>

        <Separator orientation="vertical" className="h-5" />

        {/* Stats */}
        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          <span>{tableCount} table{tableCount !== 1 ? "s" : ""}</span>
          {joinCount > 0 && (
            <>
              <span>·</span>
              <span>{joinCount} join{joinCount !== 1 ? "s" : ""}</span>
            </>
          )}
        </div>
      </div>
    </TooltipProvider>
  );
}
