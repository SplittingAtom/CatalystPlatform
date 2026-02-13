"use client";

import { Settings2 } from "lucide-react";

export function EmptyState() {
  return (
    <div className="h-full flex flex-col items-center justify-center gap-3 p-6 text-center">
      <Settings2 className="h-10 w-10 text-muted-foreground" />
      <div>
        <h3 className="font-medium mb-1">No Chart Selected</h3>
        <p className="text-sm text-muted-foreground">
          Select a chart on the canvas to configure its properties
        </p>
      </div>
    </div>
  );
}
