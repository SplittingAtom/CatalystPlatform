"use client";

import { Checkbox } from "@/components/ui/checkbox";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { Lock, Users, Globe } from "lucide-react";
import { useAuth } from "@/components/auth/auth-provider";
import { VISIBILITY_DESCRIPTIONS } from "@/types/gists";
import type { GistVisibility } from "@/types/gists";

interface GistVisibilitySelectorProps {
  visibility: GistVisibility;
  onVisibilityChange: (visibility: GistVisibility) => void;
  groupIds: string[];
  onGroupIdsChange: (groupIds: string[]) => void;
}

const VISIBILITY_OPTIONS = [
  {
    value: "private" as GistVisibility,
    label: "Private",
    icon: Lock,
  },
  {
    value: "group" as GistVisibility,
    label: "Group",
    icon: Users,
  },
  {
    value: "public" as GistVisibility,
    label: "Public",
    icon: Globe,
  },
];

export function GistVisibilitySelector({
  visibility,
  onVisibilityChange,
  groupIds,
  onGroupIdsChange,
}: GistVisibilitySelectorProps) {
  const { user } = useAuth();
  const groups = user?.groups || [];

  const handleGroupToggle = (groupId: string) => {
    if (groupIds.includes(groupId)) {
      onGroupIdsChange(groupIds.filter((id) => id !== groupId));
    } else {
      onGroupIdsChange([...groupIds, groupId]);
    }
  };

  return (
    <div className="flex items-center gap-2">
      <TooltipProvider delayDuration={200}>
        <ToggleGroup
          type="single"
          value={visibility}
          onValueChange={(v) => v && onVisibilityChange(v as GistVisibility)}
          className="gap-0.5"
        >
          {VISIBILITY_OPTIONS.map((option) => {
            const Icon = option.icon;
            return (
              <Tooltip key={option.value}>
                <TooltipTrigger asChild>
                  <ToggleGroupItem
                    value={option.value}
                    aria-label={option.label}
                    className="h-9 w-9 p-0 data-[state=on]:bg-primary data-[state=on]:text-primary-foreground"
                  >
                    <Icon className="h-4 w-4" />
                  </ToggleGroupItem>
                </TooltipTrigger>
                <TooltipContent side="bottom" className="max-w-xs">
                  <p className="font-medium">{option.label}</p>
                  <p className="text-xs text-muted-foreground">
                    {VISIBILITY_DESCRIPTIONS[option.value]}
                  </p>
                </TooltipContent>
              </Tooltip>
            );
          })}
        </ToggleGroup>

        {visibility === "group" && groups.length > 0 && (
          <Tooltip>
            <TooltipTrigger asChild>
              <div className="flex items-center gap-1 px-2 py-1 bg-muted rounded text-xs">
                {groups.filter(g => groupIds.includes(g.id)).length === 0 ? (
                  <span className="text-muted-foreground">Select groups...</span>
                ) : (
                  <span>{groups.filter(g => groupIds.includes(g.id)).map(g => g.name).join(", ")}</span>
                )}
              </div>
            </TooltipTrigger>
            <TooltipContent side="bottom" className="p-2">
              {groups.length === 0 ? (
                <p className="text-sm text-muted-foreground">
                  You are not a member of any groups
                </p>
              ) : (
                <div className="space-y-1">
                  {groups.map((group) => (
                    <label
                      key={group.id}
                      className="flex items-center gap-2 p-1.5 hover:bg-accent rounded cursor-pointer"
                    >
                      <Checkbox
                        checked={groupIds.includes(group.id)}
                        onCheckedChange={() => handleGroupToggle(group.id)}
                      />
                      <span className="text-sm">{group.name}</span>
                    </label>
                  ))}
                </div>
              )}
            </TooltipContent>
          </Tooltip>
        )}
      </TooltipProvider>
    </div>
  );
}
