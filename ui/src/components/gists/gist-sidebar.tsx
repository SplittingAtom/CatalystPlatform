"use client";

import { useEffect } from "react";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Separator } from "@/components/ui/separator";
import { FolderOpen, Star, Users, Globe } from "lucide-react";
import { getPopularTags } from "@/lib/gists-api";
import type { GistScope, TagSuggestion } from "@/types/gists";

interface GistSidebarProps {
  scope: GistScope;
  onScopeChange: (scope: GistScope) => void;
  selectedTags: string[];
  onTagSelect: (tag: string) => void;
  popularTags: TagSuggestion[];
  onPopularTagsChange: (tags: TagSuggestion[]) => void;
}

const SCOPE_ITEMS: { scope: GistScope; label: string; icon: React.ReactNode }[] = [
  { scope: "my", label: "My Gists", icon: <FolderOpen className="h-4 w-4" /> },
  { scope: "starred", label: "Starred", icon: <Star className="h-4 w-4" /> },
  { scope: "group", label: "Group", icon: <Users className="h-4 w-4" /> },
  { scope: "public", label: "Public", icon: <Globe className="h-4 w-4" /> },
];

export function GistSidebar({
  scope,
  onScopeChange,
  selectedTags,
  onTagSelect,
  popularTags,
  onPopularTagsChange,
}: GistSidebarProps) {
  useEffect(() => {
    const fetchTags = async () => {
      const result = await getPopularTags(15);
      if (result.data) {
        onPopularTagsChange(result.data);
      }
    };
    fetchTags();
  }, [onPopularTagsChange]);

  return (
    <div className="w-48 border-r bg-muted/30 flex flex-col">
      <ScrollArea className="flex-1">
        <div className="p-3 space-y-1">
          {SCOPE_ITEMS.map((item) => (
            <Button
              key={item.scope}
              variant={scope === item.scope ? "secondary" : "ghost"}
              size="sm"
              className={cn(
                "w-full justify-start gap-2",
                scope === item.scope && "bg-secondary"
              )}
              onClick={() => onScopeChange(item.scope)}
            >
              {item.icon}
              {item.label}
            </Button>
          ))}
        </div>

        <Separator className="my-2" />

        <div className="p-3">
          <h4 className="text-xs font-medium text-muted-foreground mb-2">
            Popular Tags
          </h4>
          <div className="flex flex-wrap gap-1">
            {popularTags.map((tag) => (
              <Badge
                key={tag.name}
                variant={selectedTags.includes(tag.name) ? "default" : "outline"}
                className={cn(
                  "cursor-pointer text-xs",
                  selectedTags.includes(tag.name)
                    ? "bg-primary"
                    : "hover:bg-secondary"
                )}
                onClick={() => onTagSelect(tag.name)}
              >
                {tag.name}
                <span className="ml-1 text-muted-foreground">
                  ({tag.usage_count})
                </span>
              </Badge>
            ))}
            {popularTags.length === 0 && (
              <p className="text-xs text-muted-foreground">No tags yet</p>
            )}
          </div>
        </div>

        {selectedTags.length > 0 && (
          <>
            <Separator className="my-2" />
            <div className="p-3">
              <h4 className="text-xs font-medium text-muted-foreground mb-2">
                Active Filters
              </h4>
              <div className="flex flex-wrap gap-1">
                {selectedTags.map((tag) => (
                  <Badge
                    key={tag}
                    variant="default"
                    className="cursor-pointer text-xs"
                    onClick={() => onTagSelect(tag)}
                  >
                    {tag}
                    <span className="ml-1">&times;</span>
                  </Badge>
                ))}
              </div>
            </div>
          </>
        )}
      </ScrollArea>
    </div>
  );
}
