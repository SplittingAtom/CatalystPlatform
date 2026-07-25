"use client";

import { ArrowLeft } from "lucide-react";

/** Back link to the Foundry Settings hub, shown atop the settings sub-pages
 * (Runtimes, Containers, Packages, Models, Storage) now that they no longer
 * live in the top navigation bar. */
export function SettingsBackLink() {
  return (
    <a
      href="/settings"
      className="inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground transition-colors"
    >
      <ArrowLeft className="h-4 w-4" />
      Foundry Settings
    </a>
  );
}
