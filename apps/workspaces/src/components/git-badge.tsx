"use client";

import { useCallback, useState } from "react";
import { Check } from "lucide-react";
import { wlGit, type GitStatus } from "@/lib/api";
import { usePolling } from "@/lib/use-polling";

/** Small git-sync badge for instance rows: green "synced", amber
 * "N uncommitted", blue "N to push". Renders nothing until the status
 * loads (and stays hidden when the container has no repo / isn't ours).
 * Clicking navigates to the embedded view where the user can commit. */
export function GitBadge({ id }: { id: string }) {
  const [git, setGit] = useState<GitStatus | null>(null);
  const [hidden, setHidden] = useState(false);

  const poll = useCallback(() => {
    wlGit(id)
      .then((g) => setGit(g))
      .catch(() => setHidden(true));
  }, [id]);
  usePolling(poll, 60000); // paused while the tab is hidden

  if (hidden || !git) return null;

  const state = git.dirty > 0
    ? { cls: "border-amber-500/50 bg-amber-500/10 text-amber-500", label: `${git.dirty} uncommitted` }
    : git.ahead > 0
      ? { cls: "border-sky-500/50 bg-sky-500/10 text-sky-500", label: `${git.ahead} to push` }
      : { cls: "border-status-success/50 bg-status-success/10 text-status-success", label: "synced" };

  return (
    <a href={`/runtimes/${id}/open`} target="_blank" rel="noreferrer"
      title={`${git.branch} — last: ${git.last_sha} ${git.last_message} (${git.last_when}). Click to open and commit.`}
      onClick={(e) => e.stopPropagation()}
      className={`flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs hover:opacity-80 ${state.cls}`}>
      {git.dirty === 0 && git.ahead === 0 && <Check className="h-3 w-3" />}
      {state.label}
    </a>
  );
}
