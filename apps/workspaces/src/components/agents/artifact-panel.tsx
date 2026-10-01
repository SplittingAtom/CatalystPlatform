"use client";

import { PanelRight } from "lucide-react";
import { EmptyState } from "@catalyst/ui";

/** Right pane placeholder; ticket 6a7a0021 fills it with the sandboxed
 * artifact viewer (html/svg iframe, code view, MinIO-backed history). */
export function ArtifactPanel() {
  return (
    <aside className="hidden xl:block w-80 shrink-0 border-l pl-4" data-testid="artifact-panel">
      <EmptyState icon={<PanelRight />} title="Artifacts" description="Charts, pages and code your agent creates will open here." />
    </aside>
  );
}
