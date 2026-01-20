"use client";

import { useState, useRef, useEffect } from "react";
import {
  Trash2,
  ChevronUp,
  ChevronDown,
  Plus,
  MoreHorizontal,
  Edit,
  Check,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { cn } from "@/lib/utils";
import type { MarkdownCell } from "@/types/notebook";

// Simple markdown renderer - can be replaced with react-markdown later
function renderMarkdown(source: string): string {
  // Basic markdown rendering
  let html = source
    // Headers
    .replace(/^### (.+)$/gm, '<h3 class="text-lg font-semibold mt-4 mb-2">$1</h3>')
    .replace(/^## (.+)$/gm, '<h2 class="text-xl font-semibold mt-4 mb-2">$1</h2>')
    .replace(/^# (.+)$/gm, '<h1 class="text-2xl font-bold mt-4 mb-2">$1</h1>')
    // Bold
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    // Italic
    .replace(/\*(.+?)\*/g, "<em>$1</em>")
    // Code inline
    .replace(/`([^`]+)`/g, '<code class="bg-muted px-1 rounded text-sm font-mono">$1</code>')
    // Code blocks
    .replace(
      /```(\w*)\n([\s\S]*?)```/g,
      '<pre class="bg-muted p-3 rounded mt-2 mb-2 overflow-x-auto"><code class="text-sm font-mono">$2</code></pre>'
    )
    // Lists
    .replace(/^\- (.+)$/gm, '<li class="ml-4">$1</li>')
    .replace(/^\d+\. (.+)$/gm, '<li class="ml-4 list-decimal">$1</li>')
    // Links
    .replace(/\[(.+?)\]\((.+?)\)/g, '<a href="$2" class="text-primary underline">$1</a>')
    // Line breaks
    .replace(/\n\n/g, "</p><p class='mt-2'>")
    .replace(/\n/g, "<br />");

  return `<p>${html}</p>`;
}

interface MarkdownCellProps {
  cell: MarkdownCell;
  isActive: boolean;
  onFocus: () => void;
  onSourceChange: (source: string) => void;
  onDelete: () => void;
  onMoveUp: () => void;
  onMoveDown: () => void;
  onAddCellBelow: (type: "code" | "markdown") => void;
  canMoveUp: boolean;
  canMoveDown: boolean;
  canDelete: boolean;
}

export function MarkdownCellComponent({
  cell,
  isActive,
  onFocus,
  onSourceChange,
  onDelete,
  onMoveUp,
  onMoveDown,
  onAddCellBelow,
  canMoveUp,
  canMoveDown,
  canDelete,
}: MarkdownCellProps) {
  const [isEditing, setIsEditing] = useState(!cell.source);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  // Auto-resize textarea
  useEffect(() => {
    if (isEditing && textareaRef.current) {
      textareaRef.current.style.height = "auto";
      textareaRef.current.style.height = `${textareaRef.current.scrollHeight}px`;
      textareaRef.current.focus();
    }
  }, [isEditing, cell.source]);

  const handleDoubleClick = () => {
    setIsEditing(true);
    onFocus();
  };

  const handleBlur = () => {
    if (cell.source.trim()) {
      setIsEditing(false);
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    // Escape exits edit mode
    if (e.key === "Escape" && cell.source.trim()) {
      setIsEditing(false);
    }
    // Shift+Enter exits edit mode
    if (e.key === "Enter" && e.shiftKey && cell.source.trim()) {
      e.preventDefault();
      setIsEditing(false);
    }
  };

  return (
    <div
      className={cn(
        "border rounded-lg overflow-hidden transition-colors group",
        isActive ? "border-primary" : "border-border"
      )}
    >
      {/* Cell header */}
      <div className="flex items-center gap-2 px-2 py-1 bg-muted/50 border-b">
        <div className="text-xs text-muted-foreground font-mono">Markdown</div>

        <div className="flex-1" />

        {/* Cell toolbar */}
        <div className="flex items-center gap-1 opacity-0 group-hover:opacity-100 transition-opacity">
          {isEditing ? (
            <Button
              variant="ghost"
              size="icon"
              className="h-6 w-6"
              onClick={() => cell.source.trim() && setIsEditing(false)}
            >
              <Check className="h-3 w-3" />
            </Button>
          ) : (
            <Button
              variant="ghost"
              size="icon"
              className="h-6 w-6"
              onClick={() => setIsEditing(true)}
            >
              <Edit className="h-3 w-3" />
            </Button>
          )}

          <Button
            variant="ghost"
            size="icon"
            className="h-6 w-6"
            onClick={onMoveUp}
            disabled={!canMoveUp}
          >
            <ChevronUp className="h-3 w-3" />
          </Button>

          <Button
            variant="ghost"
            size="icon"
            className="h-6 w-6"
            onClick={onMoveDown}
            disabled={!canMoveDown}
          >
            <ChevronDown className="h-3 w-3" />
          </Button>

          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon" className="h-6 w-6">
                <MoreHorizontal className="h-3 w-3" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onClick={() => onAddCellBelow("code")}>
                <Plus className="h-4 w-4 mr-2" />
                Add Code Cell Below
              </DropdownMenuItem>
              <DropdownMenuItem onClick={() => onAddCellBelow("markdown")}>
                <Plus className="h-4 w-4 mr-2" />
                Add Markdown Cell Below
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem
                onClick={onDelete}
                disabled={!canDelete}
                className="text-destructive"
              >
                <Trash2 className="h-4 w-4 mr-2" />
                Delete Cell
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </div>

      {/* Content */}
      <div className="p-3" onDoubleClick={handleDoubleClick} onClick={onFocus}>
        {isEditing ? (
          <textarea
            ref={textareaRef}
            value={cell.source}
            onChange={(e) => onSourceChange(e.target.value)}
            onBlur={handleBlur}
            onKeyDown={handleKeyDown}
            className={cn(
              "w-full bg-transparent resize-none font-mono text-sm",
              "focus:outline-none",
              "placeholder:text-muted-foreground",
              "min-h-[2.5rem]"
            )}
            placeholder="Enter markdown text..."
            spellCheck={false}
            rows={1}
          />
        ) : (
          <div
            className="prose prose-sm dark:prose-invert max-w-none"
            dangerouslySetInnerHTML={{ __html: renderMarkdown(cell.source) }}
          />
        )}
      </div>
    </div>
  );
}
