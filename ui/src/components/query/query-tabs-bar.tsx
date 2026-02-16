"use client";

import { useState, useRef, useEffect, useCallback } from "react";
import { Plus, X, Copy, XCircle } from "lucide-react";
import {
  DndContext,
  DragEndEvent,
  PointerSensor,
  useSensor,
  useSensors,
  closestCenter,
} from "@dnd-kit/core";
import {
  SortableContext,
  horizontalListSortingStrategy,
  useSortable,
} from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import {
  ContextMenu,
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuSeparator,
  ContextMenuTrigger,
} from "@/components/ui/context-menu";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import type { QueryTabState } from "./query-tab-types";
import { MAX_TABS } from "./query-tab-types";

interface QueryTabsBarProps {
  tabs: QueryTabState[];
  activeTabId: string;
  onSwitch: (tabId: string) => void;
  onClose: (tabId: string) => void;
  onCreate: () => void;
  onRename: (tabId: string, title: string) => void;
  onReorder: (activeId: string, overId: string) => void;
  onDuplicate: (tabId: string) => void;
  onCloseOthers: (keepTabId: string) => void;
  onCloseAll: () => void;
}

interface SortableTabProps {
  tab: QueryTabState;
  isActive: boolean;
  isOnly: boolean;
  onSwitch: (tabId: string) => void;
  onClose: (tabId: string) => void;
  onRename: (tabId: string, title: string) => void;
  onDuplicate: (tabId: string) => void;
  onCloseOthers: (tabId: string) => void;
  onCloseAll: () => void;
}

function SortableTab({
  tab,
  isActive,
  isOnly,
  onSwitch,
  onClose,
  onRename,
  onDuplicate,
  onCloseOthers,
  onCloseAll,
}: SortableTabProps) {
  const {
    attributes,
    listeners,
    setNodeRef,
    transform,
    transition,
    isDragging,
  } = useSortable({ id: tab.id });

  const [isEditing, setIsEditing] = useState(false);
  const [editValue, setEditValue] = useState(tab.title);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (isEditing && inputRef.current) {
      inputRef.current.focus();
      inputRef.current.select();
    }
  }, [isEditing]);

  const confirmRename = useCallback(() => {
    const trimmed = editValue.trim();
    if (trimmed && trimmed !== tab.title) {
      onRename(tab.id, trimmed);
    }
    setIsEditing(false);
  }, [editValue, tab.title, tab.id, onRename]);

  const style = {
    transform: CSS.Transform.toString(transform),
    transition,
  };

  return (
    <ContextMenu>
      <ContextMenuTrigger asChild>
        <div
          ref={setNodeRef}
          style={style}
          {...attributes}
          {...listeners}
          className={cn(
            "group relative flex items-center gap-1 px-3 h-8 rounded-md text-sm cursor-pointer select-none shrink-0 max-w-[180px]",
            isActive
              ? "bg-background shadow-sm border text-foreground"
              : "bg-transparent hover:bg-muted/50 text-muted-foreground",
            isDragging && "opacity-50 z-50"
          )}
          onClick={() => {
            if (!isEditing) onSwitch(tab.id);
          }}
          onDoubleClick={(e) => {
            e.stopPropagation();
            setEditValue(tab.title);
            setIsEditing(true);
          }}
        >
          {isEditing ? (
            <input
              ref={inputRef}
              className="w-full bg-transparent border-none outline-none text-sm p-0"
              value={editValue}
              onChange={(e) => setEditValue(e.target.value)}
              onBlur={confirmRename}
              onKeyDown={(e) => {
                if (e.key === "Enter") confirmRename();
                if (e.key === "Escape") setIsEditing(false);
              }}
              onClick={(e) => e.stopPropagation()}
            />
          ) : (
            <span className="truncate text-xs">{tab.title}</span>
          )}

          {!isOnly && !isEditing && (
            <button
              className="opacity-0 group-hover:opacity-100 shrink-0 rounded-sm p-0.5 hover:bg-muted transition-opacity"
              onClick={(e) => {
                e.stopPropagation();
                onClose(tab.id);
              }}
              aria-label="Close tab"
            >
              <X className="h-3 w-3" />
            </button>
          )}
        </div>
      </ContextMenuTrigger>
      <ContextMenuContent>
        <ContextMenuItem onClick={() => onDuplicate(tab.id)}>
          <Copy className="h-3.5 w-3.5 mr-2" />
          Duplicate
        </ContextMenuItem>
        <ContextMenuSeparator />
        <ContextMenuItem
          onClick={() => onClose(tab.id)}
          disabled={isOnly}
        >
          <X className="h-3.5 w-3.5 mr-2" />
          Close
        </ContextMenuItem>
        <ContextMenuItem
          onClick={() => onCloseOthers(tab.id)}
          disabled={isOnly}
        >
          <XCircle className="h-3.5 w-3.5 mr-2" />
          Close Others
        </ContextMenuItem>
        <ContextMenuItem onClick={onCloseAll}>
          <XCircle className="h-3.5 w-3.5 mr-2" />
          Close All
        </ContextMenuItem>
      </ContextMenuContent>
    </ContextMenu>
  );
}

export function QueryTabsBar({
  tabs,
  activeTabId,
  onSwitch,
  onClose,
  onCreate,
  onRename,
  onReorder,
  onDuplicate,
  onCloseOthers,
  onCloseAll,
}: QueryTabsBarProps) {
  const sensors = useSensors(
    useSensor(PointerSensor, {
      activationConstraint: { distance: 8 },
    })
  );

  function handleDragEnd(event: DragEndEvent) {
    const { active, over } = event;
    if (over && active.id !== over.id) {
      onReorder(active.id as string, over.id as string);
    }
  }

  const atLimit = tabs.length >= MAX_TABS;

  return (
    <div className="flex items-center gap-0.5 px-2 py-1 border-b bg-muted/30 overflow-x-auto [&::-webkit-scrollbar]:hidden [-ms-overflow-style:none] [scrollbar-width:none]">
      <DndContext
        sensors={sensors}
        collisionDetection={closestCenter}
        onDragEnd={handleDragEnd}
      >
        <SortableContext
          items={tabs.map((t) => t.id)}
          strategy={horizontalListSortingStrategy}
        >
          {tabs.map((tab) => (
            <SortableTab
              key={tab.id}
              tab={tab}
              isActive={tab.id === activeTabId}
              isOnly={tabs.length === 1}
              onSwitch={onSwitch}
              onClose={onClose}
              onRename={onRename}
              onDuplicate={onDuplicate}
              onCloseOthers={onCloseOthers}
              onCloseAll={onCloseAll}
            />
          ))}
        </SortableContext>
      </DndContext>

      <TooltipProvider>
        <Tooltip>
          <TooltipTrigger asChild>
            <button
              className={cn(
                "shrink-0 rounded-md p-1 hover:bg-muted transition-colors ml-1",
                atLimit && "opacity-50 cursor-not-allowed"
              )}
              onClick={() => {
                if (!atLimit) onCreate();
              }}
              disabled={atLimit}
              aria-label="New query tab"
            >
              <Plus className="h-3.5 w-3.5" />
            </button>
          </TooltipTrigger>
          <TooltipContent side="bottom">
            {atLimit ? `Maximum ${MAX_TABS} tabs` : "New tab (Ctrl+T)"}
          </TooltipContent>
        </Tooltip>
      </TooltipProvider>
    </div>
  );
}
