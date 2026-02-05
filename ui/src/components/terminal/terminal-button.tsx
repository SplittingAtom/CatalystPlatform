"use client";

import { Terminal } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
  TooltipProvider,
} from "@/components/ui/tooltip";
import { useTerminalContext } from "./terminal-provider";

export function TerminalButton() {
  const { isOpen, connectionStatus, toggle } = useTerminalContext();

  return (
    <TooltipProvider>
      <Tooltip>
        <TooltipTrigger asChild>
          <Button
            variant="ghost"
            size="sm"
            className="h-9 w-9 p-0 relative"
            onClick={toggle}
            aria-label="Toggle terminal"
          >
            <Terminal className="h-4 w-4" />
            {isOpen && (
              <span
                className={`absolute top-1.5 right-1.5 h-1.5 w-1.5 rounded-full ${
                  connectionStatus === "connected"
                    ? "bg-green-500"
                    : connectionStatus === "connecting"
                    ? "bg-yellow-500 animate-pulse"
                    : "bg-red-500"
                }`}
              />
            )}
          </Button>
        </TooltipTrigger>
        <TooltipContent>
          {isOpen ? "Close terminal" : "Open terminal"} (Ctrl+`)
        </TooltipContent>
      </Tooltip>
    </TooltipProvider>
  );
}
