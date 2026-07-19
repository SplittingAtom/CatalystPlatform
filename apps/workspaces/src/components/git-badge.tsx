"use client";

import { useEffect, useState } from "react";
import { Check } from "lucide-react";
import { giGit, type GitStatus } from "@/lib/api";

/** Small git-sync badge for instance rows: green "synced", amber
 * "N uncommitted", blue "N to push". Renders nothing until the status
 * loads (and stays hidden when the container has no repo / isn't ours).
 * Clicking navigates to the embedded view where the user can commit. */
export function GitBadge({ id }: { id: string }) {
  const [git, setGit] = useState<GitStatus | null>(null);
  const [hidden, setHidden] = useState(false);

  useEffect(() => {
    let active = true;
    const poll = () =>
      giGit(id)
        .then((g) => { if (active) setGit(g); })
        .catch(() => { if (active) setHidden(true); });
    poll();
    const t = setInterval(poll, 60000);
    return () => { active = false; clearInterval(t); };
  }, [id]);

  if (hidden || !git) return null;

  const state = git.dirty > 0
    ? { cls: "border-amber-500/50 bg-amber-500/10 text-amber-500", label: `${git.dirty} uncommitted` }
    : git.ahead > 0
      ? { cls: "border-sky-500/50 bg-sky-500/10 text-sky-500", label: `${git.ahead} to push` }
      : { cls: "border-status-success/50 bg-status-success/10 text-status-success", label: "synced" };

  return (
    <a href={`/instances/${id}/open`} target="_blank" rel="noreferrer"
      title={`${git.branch} — last: ${git.last_sha} ${git.last_message} (${git.last_when}). Click to open and commit.`}
      onClick={(e) => e.stopPropagation()}
      className={`flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs hover:opacity-80 ${state.cls}`}>
      {git.dirty === 0 && git.ahead === 0 && <Check className="h-3 w-3" />}
      {state.label}
    </a>
  );
}
