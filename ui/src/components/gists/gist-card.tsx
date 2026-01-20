"use client";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Lock, Users, Globe, Star, Eye, FileCode, Clock } from "lucide-react";
import { cn } from "@/lib/utils";
import { LANGUAGE_LABELS } from "@/types/gists";
import type { GistSummary, GistVisibility } from "@/types/gists";

interface GistCardProps {
  gist: GistSummary;
  onClick: () => void;
  onStar: () => void;
}

const VISIBILITY_ICONS: Record<GistVisibility, React.ReactNode> = {
  private: <Lock className="h-3 w-3" />,
  group: <Users className="h-3 w-3" />,
  public: <Globe className="h-3 w-3" />,
};

function formatRelativeTime(dateString: string): string {
  const date = new Date(dateString);
  const now = new Date();
  const diffMs = now.getTime() - date.getTime();
  const diffMins = Math.floor(diffMs / 60000);
  const diffHours = Math.floor(diffMins / 60);
  const diffDays = Math.floor(diffHours / 24);

  if (diffMins < 1) return "just now";
  if (diffMins < 60) return `${diffMins}m ago`;
  if (diffHours < 24) return `${diffHours}h ago`;
  if (diffDays < 30) return `${diffDays}d ago`;
  return date.toLocaleDateString();
}

export function GistCard({ gist, onClick, onStar }: GistCardProps) {
  const handleStarClick = (e: React.MouseEvent) => {
    e.stopPropagation();
    onStar();
  };

  return (
    <div
      className="flex items-center gap-3 px-3 py-2 border-b cursor-pointer hover:bg-accent/50 transition-colors"
      onClick={onClick}
    >
      {/* Visibility icon */}
      <span className="text-muted-foreground shrink-0">
        {VISIBILITY_ICONS[gist.visibility]}
      </span>

      {/* Title and description */}
      <div className="flex-1 min-w-0">
        <div className="flex items-center gap-2">
          <span className="font-medium truncate">{gist.title}</span>
          {gist.description && (
            <span className="text-sm text-muted-foreground truncate hidden sm:inline">
              — {gist.description}
            </span>
          )}
        </div>
      </div>

      {/* Tags (max 2) */}
      {gist.tags.length > 0 && (
        <div className="hidden md:flex items-center gap-1 shrink-0">
          {gist.tags.slice(0, 2).map((tag) => (
            <Badge key={tag.id} variant="secondary" className="text-xs py-0">
              {tag.name}
            </Badge>
          ))}
          {gist.tags.length > 2 && (
            <span className="text-xs text-muted-foreground">+{gist.tags.length - 2}</span>
          )}
        </div>
      )}

      {/* Stats */}
      <div className="flex items-center gap-3 text-xs text-muted-foreground shrink-0">
        <span className="flex items-center gap-1">
          <FileCode className="h-3 w-3" />
          {LANGUAGE_LABELS[gist.language]}
        </span>

        <span className="flex items-center gap-1">
          <Clock className="h-3 w-3" />
          {formatRelativeTime(gist.updated_at)}
        </span>

        <span className="flex items-center gap-1">
          <Eye className="h-3 w-3" />
          {gist.view_count}
        </span>
      </div>

      {/* Star button */}
      <Button
        variant="ghost"
        size="sm"
        className={cn(
          "shrink-0 h-7 w-7 p-0",
          gist.is_starred && "text-yellow-500"
        )}
        onClick={handleStarClick}
      >
        <Star
          className={cn("h-4 w-4", gist.is_starred && "fill-current")}
        />
      </Button>
    </div>
  );
}
