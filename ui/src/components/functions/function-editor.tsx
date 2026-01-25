"use client";

import { useCallback, useMemo } from "react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { Save, Code, Globe, Lock, Users, Loader2 } from "lucide-react";
import CodeMirror from "@uiw/react-codemirror";
import { python } from "@codemirror/lang-python";
import { oneDark } from "@codemirror/theme-one-dark";
import { useTheme } from "next-themes";
import { useDroppable } from "@dnd-kit/core";
import type { Function } from "@/types/functions";

interface FunctionEditorProps {
  func: Function | null;
  code: string;
  onCodeChange: (code: string) => void;
  isLoading: boolean;
  hasUnsavedChanges: boolean;
  onSave: () => void;
  isSaving: boolean;
  onInsertTable?: (tablePath: string) => void;
}

function VisibilityIcon({
  visibility,
}: {
  visibility: "private" | "group" | "public";
}) {
  switch (visibility) {
    case "public":
      return <Globe className="h-3 w-3" />;
    case "group":
      return <Users className="h-3 w-3" />;
    case "private":
    default:
      return <Lock className="h-3 w-3" />;
  }
}

export function FunctionEditor({
  func,
  code,
  onCodeChange,
  isLoading,
  hasUnsavedChanges,
  onSave,
  isSaving,
  onInsertTable,
}: FunctionEditorProps) {
  const { resolvedTheme } = useTheme();

  // Set up droppable for table drag-drop
  const { setNodeRef, isOver } = useDroppable({
    id: "function-editor-drop",
    data: {
      accepts: ["table"],
    },
  });

  // CodeMirror theme based on current theme
  const editorTheme = useMemo(() => {
    return resolvedTheme === "dark" || resolvedTheme === "tokyo-night" ? oneDark : undefined;
  }, [resolvedTheme]);

  // Keyboard shortcut handler
  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key === "s") {
        e.preventDefault();
        if (hasUnsavedChanges && !isSaving) {
          onSave();
        }
      }
    },
    [hasUnsavedChanges, isSaving, onSave]
  );

  if (isLoading) {
    return (
      <div className="h-full flex flex-col">
        <div className="border-b px-4 py-2 flex items-center gap-2">
          <Skeleton className="h-5 w-32" />
          <Skeleton className="h-5 w-16" />
        </div>
        <div className="flex-1 p-4">
          <Skeleton className="h-full w-full" />
        </div>
      </div>
    );
  }

  if (!func) {
    return (
      <div className="h-full flex items-center justify-center text-muted-foreground">
        <div className="text-center">
          <Code className="h-12 w-12 mx-auto mb-4 opacity-50" />
          <p>Select a function to edit</p>
          <p className="text-sm mt-1">or create a new one</p>
        </div>
      </div>
    );
  }

  return (
    <div
      ref={setNodeRef}
      className="h-full flex flex-col"
      onKeyDown={handleKeyDown}
    >
      {/* Header */}
      <div className="border-b px-4 py-2 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <span className="font-mono font-semibold">{func.name}</span>
          <Badge variant="outline" className="text-xs gap-1">
            <VisibilityIcon visibility={func.visibility} />
            {func.visibility}
          </Badge>
          <Badge variant="outline" className="text-xs">
            v{func.version}
          </Badge>
          {func.status === "enabled" && (
            <Badge variant="default" className="text-xs bg-green-600">
              Enabled
            </Badge>
          )}
          {func.status === "disabled" && (
            <Badge variant="secondary" className="text-xs">
              Disabled
            </Badge>
          )}
          {func.status === "error" && (
            <Badge variant="destructive" className="text-xs">
              Error
            </Badge>
          )}
        </div>
        <div className="flex items-center gap-2">
          {hasUnsavedChanges && (
            <span className="text-xs text-muted-foreground">Unsaved changes</span>
          )}
          <Button
            size="sm"
            onClick={onSave}
            disabled={!hasUnsavedChanges || isSaving}
          >
            {isSaving ? (
              <Loader2 className="h-4 w-4 mr-1 animate-spin" />
            ) : (
              <Save className="h-4 w-4 mr-1" />
            )}
            Save
          </Button>
        </div>
      </div>

      {/* Editor */}
      <div
        className={`flex-1 min-h-0 overflow-hidden ${
          isOver ? "ring-2 ring-primary ring-inset" : ""
        }`}
      >
        <CodeMirror
          value={code}
          height="100%"
          theme={editorTheme}
          extensions={[python()]}
          onChange={onCodeChange}
          className="h-full text-sm"
          basicSetup={{
            lineNumbers: true,
            highlightActiveLineGutter: true,
            highlightSpecialChars: true,
            foldGutter: true,
            dropCursor: true,
            allowMultipleSelections: true,
            indentOnInput: true,
            bracketMatching: true,
            closeBrackets: true,
            autocompletion: true,
            rectangularSelection: true,
            crosshairCursor: false,
            highlightActiveLine: true,
            highlightSelectionMatches: true,
            closeBracketsKeymap: true,
            searchKeymap: true,
            foldKeymap: true,
            completionKeymap: true,
            lintKeymap: true,
          }}
        />
      </div>

      {/* Drop zone indicator */}
      {isOver && (
        <div className="absolute inset-0 bg-primary/10 flex items-center justify-center pointer-events-none">
          <div className="bg-background border-2 border-dashed border-primary rounded-lg p-6 text-center">
            <p className="font-medium">Drop table to insert load_table()</p>
          </div>
        </div>
      )}
    </div>
  );
}
