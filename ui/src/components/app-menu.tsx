"use client";

import { CatalystLogo } from "@/components/catalyst-logo";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";

interface AppMenuProps {
  onHomeClick?: () => void;
}

export function AppMenu({ onHomeClick }: AppMenuProps) {
  return (
    <TooltipProvider>
      <Tooltip>
        <TooltipTrigger asChild>
          <button
            onClick={onHomeClick}
            className="flex items-center gap-2 hover:opacity-80 transition-opacity focus:outline-none px-2 py-1 rounded-md hover:bg-muted"
          >
            <CatalystLogo className="h-6 w-6 text-primary" />
            <h1 className="text-xl font-semibold">Catalyst</h1>
          </button>
        </TooltipTrigger>
        <TooltipContent>
          <p>Go to Home</p>
        </TooltipContent>
      </Tooltip>
    </TooltipProvider>
  );
}
