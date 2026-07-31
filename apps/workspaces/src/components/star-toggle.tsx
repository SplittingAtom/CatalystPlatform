"use client";

import { Star } from "lucide-react";
import { Tooltip, useToast } from "@catalyst/ui";
import type { FavoriteEntity } from "@/lib/api";
import { isStarred, toggleFavorite, useFavoriteKeys } from "@/lib/favorites-store";

/**
 * Per-user star for a Project or Workload (spec e9523fa8 D14).
 *
 * Private: no counts, no social surface. Available regardless of `mine` — you
 * can star a teammate's Workload, because a star is a bookmark, not a
 * permission.
 */
export function StarToggle({ type, id, name, size = "md" }: {
  type: FavoriteEntity;
  id: string;
  /** Used in the tooltip so the control says what it will star. */
  name: string;
  size?: "sm" | "md";
}) {
  const keys = useFavoriteKeys();
  const toast = useToast();
  const starred = isStarred(keys, type, id);
  const icon = size === "sm" ? "h-3.5 w-3.5" : "h-4 w-4";

  const onClick = async (e: React.MouseEvent) => {
    e.preventDefault();
    e.stopPropagation();
    try {
      await toggleFavorite(type, id);
    } catch (err) {
      toast.error(`Could not update star: ${(err as Error).message}`);
    }
  };

  return (
    <Tooltip align="right" side="bottom"
      label={starred ? `Remove ${name} from Starred` : `Star ${name} — it shows on the Foundry home page`}>
      <button type="button" onClick={onClick} aria-pressed={starred}
        aria-label={starred ? `Unstar ${name}` : `Star ${name}`}
        className="p-1 rounded hover:bg-secondary text-muted-foreground hover:text-status-warning">
        <Star className={`${icon} ${starred ? "fill-status-warning text-status-warning" : ""}`} />
      </button>
    </Tooltip>
  );
}
