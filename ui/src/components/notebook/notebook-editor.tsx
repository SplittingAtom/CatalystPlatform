"use client";

import { useCallback, useEffect, useState } from "react";
import {
  ArrowLeft,
  Play,
  Square,
  RotateCcw,
  Save,
  Plus,
  FileText,
  Download,
  GripVertical,
  Keyboard,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import {
  DndContext,
  closestCenter,
  KeyboardSensor,
  PointerSensor,
  useSensor,
  useSensors,
  DragEndEvent,
  DragOverlay,
  DragStartEvent,
} from "@dnd-kit/core";
import {
  arrayMove,
  SortableContext,
  sortableKeyboardCoordinates,
  useSortable,
  verticalListSortingStrategy,
} from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { KernelStatusIndicator } from "./kernel-status";
import { CodeCell } from "./code-cell";
import { MarkdownCellComponent } from "./markdown-cell";
import { exportNotebook } from "@/lib/notebook-api";
import { cn } from "@/lib/utils";
import type { Notebook, KernelStatus, Cell } from "@/types/notebook";

interface SortableCellWrapperProps {
  id: string;
  children: React.ReactNode;
}

function SortableCellWrapper({ id, children }: SortableCellWrapperProps) {
  const {
    attributes,
    listeners,
    setNodeRef,
    transform,
    transition,
    isDragging,
  } = useSortable({ id });

  const style = {
    transform: CSS.Transform.toString(transform),
    transition,
    opacity: isDragging ? 0.5 : 1,
  };

  return (
    <div ref={setNodeRef} style={style} className="relative group/sortable">
      {/* Drag handle */}
      <div
        {...attributes}
        {...listeners}
        className={cn(
          "absolute -left-6 top-1/2 -translate-y-1/2 p-1 rounded cursor-grab",
          "opacity-0 group-hover/sortable:opacity-100 transition-opacity",
          "hover:bg-muted"
        )}
      >
        <GripVertical className="h-4 w-4 text-muted-foreground" />
      </div>
      {children}
    </div>
  );
}

// Keyboard shortcuts data
const KEYBOARD_SHORTCUTS = [
  { category: "Execution", shortcuts: [
    { keys: ["Shift", "Enter"], description: "Execute cell and move to next" },
    { keys: ["Ctrl/Cmd", "Enter"], description: "Execute cell" },
  ]},
  { category: "File", shortcuts: [
    { keys: ["Ctrl/Cmd", "S"], description: "Save notebook" },
  ]},
  { category: "Editing", shortcuts: [
    { keys: ["Tab"], description: "Indent / autocomplete" },
    { keys: ["Ctrl", "Space"], description: "Trigger autocomplete" },
  ]},
  { category: "Cells", shortcuts: [
    { keys: ["Drag"], description: "Reorder cells" },
  ]},
];

function KeyboardShortcutsHelp() {
  return (
    <Dialog>
      <DialogTrigger asChild>
        <Button variant="outline" size="sm" title="Keyboard Shortcuts">
          <Keyboard className="h-4 w-4" />
        </Button>
      </DialogTrigger>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>Keyboard Shortcuts</DialogTitle>
        </DialogHeader>
        <div className="space-y-4 py-4">
          {KEYBOARD_SHORTCUTS.map((category) => (
            <div key={category.category}>
              <h4 className="font-medium text-sm mb-2">{category.category}</h4>
              <div className="space-y-2">
                {category.shortcuts.map((shortcut, idx) => (
                  <div key={idx} className="flex items-center justify-between text-sm">
                    <span className="text-muted-foreground">{shortcut.description}</span>
                    <div className="flex items-center gap-1">
                      {shortcut.keys.map((key, keyIdx) => (
                        <span key={keyIdx}>
                          {keyIdx > 0 && <span className="text-muted-foreground mx-0.5">+</span>}
                          <kbd className="px-2 py-0.5 bg-muted rounded text-xs font-mono">{key}</kbd>
                        </span>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
      </DialogContent>
    </Dialog>
  );
}

interface NotebookEditorProps {
  notebook: Notebook;
  path: string;
  isDirty: boolean;
  activeCellId: string | null;
  executingCellId: string | null;
  kernelStatus: KernelStatus;
  onClose: () => void;
  onSave: () => void;
  onAddCell: (type: "code" | "markdown", afterId?: string) => void;
  onDeleteCell: (id: string) => void;
  onUpdateCellSource: (id: string, source: string) => void;
  onMoveCell: (id: string, direction: "up" | "down") => void;
  onReorderCells: (activeId: string, overId: string) => void;
  onExecuteCell: (id: string) => void;
  onExecuteAll: () => void;
  onInterrupt: () => void;
  onRestart: () => void;
  onSetActiveCell: (id: string | null) => void;
}

export function NotebookEditor({
  notebook,
  path,
  isDirty,
  activeCellId,
  executingCellId,
  kernelStatus,
  onClose,
  onSave,
  onAddCell,
  onDeleteCell,
  onUpdateCellSource,
  onMoveCell,
  onReorderCells,
  onExecuteCell,
  onExecuteAll,
  onInterrupt,
  onRestart,
  onSetActiveCell,
}: NotebookEditorProps) {
  const [activeId, setActiveId] = useState<string | null>(null);

  // DnD sensors
  const sensors = useSensors(
    useSensor(PointerSensor, {
      activationConstraint: {
        distance: 8,
      },
    }),
    useSensor(KeyboardSensor, {
      coordinateGetter: sortableKeyboardCoordinates,
    })
  );

  // Keyboard shortcuts
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      // Ctrl+S / Cmd+S to save
      if ((e.ctrlKey || e.metaKey) && e.key === "s") {
        e.preventDefault();
        onSave();
      }
      // Ctrl+Enter to execute current cell
      if ((e.ctrlKey || e.metaKey) && e.key === "Enter" && activeCellId) {
        e.preventDefault();
        onExecuteCell(activeCellId);
      }
      // Shift+Enter to execute and move to next cell
      if (e.shiftKey && e.key === "Enter" && activeCellId) {
        e.preventDefault();
        onExecuteCell(activeCellId);
        // Move to next cell
        const currentIndex = notebook.cells.findIndex(
          (c) => c.id === activeCellId
        );
        if (currentIndex < notebook.cells.length - 1) {
          onSetActiveCell(notebook.cells[currentIndex + 1].id);
        } else {
          // Add new cell at the end
          onAddCell("code");
        }
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [activeCellId, notebook.cells, onSave, onExecuteCell, onSetActiveCell, onAddCell]);

  // Export notebook as Python script
  const handleExport = async () => {
    try {
      const script = await exportNotebook(path);
      const blob = new Blob([script], { type: "text/x-python" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${notebook.metadata.name}.py`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (error) {
      console.error("Failed to export notebook:", error);
    }
  };

  const handleDragStart = (event: DragStartEvent) => {
    setActiveId(event.active.id as string);
  };

  const handleDragEnd = (event: DragEndEvent) => {
    const { active, over } = event;
    setActiveId(null);

    if (over && active.id !== over.id) {
      onReorderCells(active.id as string, over.id as string);
    }
  };

  const isExecuting = kernelStatus.state === "busy";
  const kernelReady = kernelStatus.state === "idle" || kernelStatus.state === "busy";

  const activeCell = activeId
    ? notebook.cells.find((c) => c.id === activeId)
    : null;

  return (
    <div className="flex flex-col h-full">
      {/* Toolbar */}
      <div className="border-b px-4 py-2 flex items-center gap-2">
        <Button variant="ghost" size="sm" onClick={onClose}>
          <ArrowLeft className="h-4 w-4 mr-1" />
          Back
        </Button>

        <div className="flex items-center gap-1 ml-2">
          <FileText className="h-4 w-4 text-muted-foreground" />
          <span className="font-medium">{notebook.metadata.name}</span>
          {isDirty && <span className="text-muted-foreground">*</span>}
        </div>

        <div className="flex-1" />

        {/* Execution controls */}
        <Button
          variant="outline"
          size="sm"
          onClick={onExecuteAll}
          disabled={isExecuting}
        >
          <Play className="h-4 w-4 mr-1" />
          Run All
        </Button>

        {isExecuting ? (
          <Button variant="outline" size="sm" onClick={onInterrupt}>
            <Square className="h-4 w-4 mr-1" />
            Stop
          </Button>
        ) : (
          <Button variant="outline" size="sm" onClick={onRestart}>
            <RotateCcw className="h-4 w-4 mr-1" />
            Restart
          </Button>
        )}

        <div className="w-px h-6 bg-border mx-2" />

        <Button variant="outline" size="sm" onClick={onSave} disabled={!isDirty}>
          <Save className="h-4 w-4 mr-1" />
          Save
        </Button>

        <Button variant="outline" size="sm" onClick={handleExport}>
          <Download className="h-4 w-4 mr-1" />
          Export
        </Button>

        <KeyboardShortcutsHelp />

        <div className="w-px h-6 bg-border mx-2" />

        <KernelStatusIndicator status={kernelStatus} />
      </div>

      {/* Add cell buttons */}
      <div className="border-b px-4 py-1 flex items-center gap-2">
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="ghost" size="sm">
              <Plus className="h-4 w-4 mr-1" />
              Add Cell
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent>
            <DropdownMenuItem onClick={() => onAddCell("code")}>
              Code Cell
            </DropdownMenuItem>
            <DropdownMenuItem onClick={() => onAddCell("markdown")}>
              Markdown Cell
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>

        <span className="text-xs text-muted-foreground">
          {notebook.cells.length} cell{notebook.cells.length !== 1 ? "s" : ""}
        </span>

        <span className="text-xs text-muted-foreground ml-2">
          Drag cells to reorder
        </span>
      </div>

      {/* Cells with DnD */}
      <ScrollArea className="flex-1">
        <div className="p-4 pl-10 space-y-4">
          <DndContext
            sensors={sensors}
            collisionDetection={closestCenter}
            onDragStart={handleDragStart}
            onDragEnd={handleDragEnd}
          >
            <SortableContext
              items={notebook.cells.map((c) => c.id)}
              strategy={verticalListSortingStrategy}
            >
              {notebook.cells.map((cell, index) => (
                <SortableCellWrapper key={cell.id} id={cell.id}>
                  {cell.cell_type === "code" ? (
                    <CodeCell
                      cell={cell}
                      isActive={cell.id === activeCellId}
                      isExecuting={cell.id === executingCellId}
                      onFocus={() => onSetActiveCell(cell.id)}
                      onSourceChange={(source) => onUpdateCellSource(cell.id, source)}
                      onExecute={() => onExecuteCell(cell.id)}
                      onDelete={() => onDeleteCell(cell.id)}
                      onMoveUp={() => onMoveCell(cell.id, "up")}
                      onMoveDown={() => onMoveCell(cell.id, "down")}
                      onAddCellBelow={(type) => onAddCell(type, cell.id)}
                      canMoveUp={index > 0}
                      canMoveDown={index < notebook.cells.length - 1}
                      canDelete={notebook.cells.length > 1}
                      kernelReady={kernelReady}
                    />
                  ) : (
                    <MarkdownCellComponent
                      cell={cell}
                      isActive={cell.id === activeCellId}
                      onFocus={() => onSetActiveCell(cell.id)}
                      onSourceChange={(source) => onUpdateCellSource(cell.id, source)}
                      onDelete={() => onDeleteCell(cell.id)}
                      onMoveUp={() => onMoveCell(cell.id, "up")}
                      onMoveDown={() => onMoveCell(cell.id, "down")}
                      onAddCellBelow={(type) => onAddCell(type, cell.id)}
                      canMoveUp={index > 0}
                      canMoveDown={index < notebook.cells.length - 1}
                      canDelete={notebook.cells.length > 1}
                    />
                  )}
                </SortableCellWrapper>
              ))}
            </SortableContext>

            {/* Drag overlay */}
            <DragOverlay>
              {activeCell && (
                <div className="opacity-80 shadow-lg">
                  {activeCell.cell_type === "code" ? (
                    <div className="border rounded-lg p-3 bg-card">
                      <pre className="text-sm font-mono truncate">
                        {activeCell.source.substring(0, 100)}...
                      </pre>
                    </div>
                  ) : (
                    <div className="border rounded-lg p-3 bg-card">
                      <p className="text-sm truncate">
                        {activeCell.source.substring(0, 100)}...
                      </p>
                    </div>
                  )}
                </div>
              )}
            </DragOverlay>
          </DndContext>

          {/* Add cell button at the bottom */}
          <div className="flex justify-center py-4">
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="outline" size="sm">
                  <Plus className="h-4 w-4 mr-1" />
                  Add Cell
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent>
                <DropdownMenuItem onClick={() => onAddCell("code")}>
                  Code Cell
                </DropdownMenuItem>
                <DropdownMenuItem onClick={() => onAddCell("markdown")}>
                  Markdown Cell
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        </div>
      </ScrollArea>
    </div>
  );
}
