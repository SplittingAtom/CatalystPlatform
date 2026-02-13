"use client";

import { LassoIcon } from "@/components/icons/lasso-icon";
import { VisualPipeline } from "./visual-pipeline";

export function WranglingTab() {
  return (
    <div className="h-full flex flex-col">
      {/* Header */}
      <div className="flex items-center px-4 py-2 border-b bg-card">
        <div className="flex items-center gap-2">
          <LassoIcon className="h-5 w-5" />
          <span className="font-medium">Data Wrangling</span>
        </div>
      </div>

      {/* Content */}
      <div className="flex-1 overflow-hidden">
        <VisualPipeline />
      </div>
    </div>
  );
}
