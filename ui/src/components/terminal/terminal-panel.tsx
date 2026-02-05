"use client";

import { useRef, useCallback, useEffect } from "react";
import { Minus, Maximize2, X, GripHorizontal } from "lucide-react";
import { useTerminalContext } from "./terminal-provider";
import { useTerminal } from "./use-terminal";
import "@xterm/xterm/css/xterm.css";

export function TerminalPanel() {
  const {
    isOpen,
    isMinimized,
    panelHeight,
    connectionStatus,
    close,
    minimize,
    maximize,
    setPanelHeight,
  } = useTerminalContext();

  const containerRef = useRef<HTMLDivElement>(null);
  const dragStartRef = useRef<{ y: number; height: number } | null>(null);
  const { fit, focus } = useTerminal(containerRef);

  // Refit when panel height changes
  useEffect(() => {
    if (isOpen && !isMinimized) {
      const timer = setTimeout(fit, 50);
      return () => clearTimeout(timer);
    }
  }, [panelHeight, isOpen, isMinimized, fit]);

  const handleDragStart = useCallback(
    (e: React.MouseEvent) => {
      e.preventDefault();
      dragStartRef.current = { y: e.clientY, height: panelHeight };

      const handleMouseMove = (ev: MouseEvent) => {
        if (!dragStartRef.current) return;
        const delta = dragStartRef.current.y - ev.clientY;
        setPanelHeight(dragStartRef.current.height + delta);
      };

      const handleMouseUp = () => {
        dragStartRef.current = null;
        document.removeEventListener("mousemove", handleMouseMove);
        document.removeEventListener("mouseup", handleMouseUp);
        fit();
      };

      document.addEventListener("mousemove", handleMouseMove);
      document.addEventListener("mouseup", handleMouseUp);
    },
    [panelHeight, setPanelHeight, fit]
  );

  if (!isOpen) return null;

  if (isMinimized) {
    return (
      <div className="border-t bg-muted/50 flex items-center px-4 py-1 flex-shrink-0">
        <button
          onClick={maximize}
          className="flex items-center gap-2 text-sm text-muted-foreground hover:text-foreground transition-colors"
        >
          <span
            className={`h-2 w-2 rounded-full ${
              connectionStatus === "connected"
                ? "bg-green-500"
                : connectionStatus === "connecting"
                ? "bg-yellow-500 animate-pulse"
                : "bg-red-500"
            }`}
          />
          Terminal
        </button>
        <div className="ml-auto flex items-center gap-1">
          <button
            onClick={maximize}
            className="p-1 text-muted-foreground hover:text-foreground transition-colors"
            aria-label="Restore terminal"
          >
            <Maximize2 className="h-3.5 w-3.5" />
          </button>
          <button
            onClick={close}
            className="p-1 text-muted-foreground hover:text-foreground transition-colors"
            aria-label="Close terminal"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="flex flex-col flex-shrink-0 border-t" style={{ height: panelHeight }}>
      {/* Drag handle */}
      <div
        onMouseDown={handleDragStart}
        className="h-1.5 cursor-row-resize bg-muted/50 hover:bg-primary/20 transition-colors flex items-center justify-center flex-shrink-0"
      >
        <GripHorizontal className="h-3 w-3 text-muted-foreground/50" />
      </div>

      {/* Toolbar */}
      <div className="flex items-center px-3 py-1 bg-muted/30 border-b flex-shrink-0">
        <div className="flex items-center gap-2 text-sm font-medium text-muted-foreground">
          <span
            className={`h-2 w-2 rounded-full ${
              connectionStatus === "connected"
                ? "bg-green-500"
                : connectionStatus === "connecting"
                ? "bg-yellow-500 animate-pulse"
                : "bg-red-500"
            }`}
          />
          Terminal
        </div>
        <div className="ml-auto flex items-center gap-1">
          <button
            onClick={minimize}
            className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-muted transition-colors"
            aria-label="Minimize terminal"
          >
            <Minus className="h-3.5 w-3.5" />
          </button>
          <button
            onClick={close}
            className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-muted transition-colors"
            aria-label="Close terminal"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {/* Terminal container */}
      <div
        ref={containerRef}
        className="flex-1 overflow-hidden"
        onClick={focus}
      />
    </div>
  );
}
