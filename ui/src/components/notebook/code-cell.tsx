"use client";

import { useState, useCallback, useMemo, useRef } from "react";
import {
  Play,
  Trash2,
  ChevronUp,
  ChevronDown,
  Plus,
  MoreHorizontal,
  Loader2,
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
import { CellOutput } from "./cell-output";
import type { CodeCell as CodeCellType } from "@/types/notebook";
import CodeMirror, { keymap, ViewUpdate } from "@uiw/react-codemirror";
import { python } from "@codemirror/lang-python";
import { autocompletion, CompletionContext, CompletionResult } from "@codemirror/autocomplete";
import { EditorView } from "@codemirror/view";
import { oneDark } from "@codemirror/theme-one-dark";
import { tokyoNight } from "@/components/query/tokyo-night-theme";
import { useTheme } from "next-themes";
import { kernelComplete } from "@/lib/notebook-api";

// Python keywords for local autocomplete (fallback)
const PYTHON_KEYWORDS = [
  "and", "as", "assert", "async", "await", "break", "class", "continue",
  "def", "del", "elif", "else", "except", "False", "finally", "for",
  "from", "global", "if", "import", "in", "is", "lambda", "None",
  "nonlocal", "not", "or", "pass", "raise", "return", "True", "try",
  "while", "with", "yield",
];

// Common builtins
const PYTHON_BUILTINS = [
  "abs", "all", "any", "bin", "bool", "bytes", "callable", "chr",
  "dict", "dir", "divmod", "enumerate", "eval", "exec", "filter",
  "float", "format", "frozenset", "getattr", "globals", "hasattr",
  "hash", "help", "hex", "id", "input", "int", "isinstance", "issubclass",
  "iter", "len", "list", "locals", "map", "max", "min", "next", "object",
  "oct", "open", "ord", "pow", "print", "property", "range", "repr",
  "reversed", "round", "set", "setattr", "slice", "sorted", "str",
  "sum", "super", "tuple", "type", "vars", "zip",
];

// Common data science libraries
const COMMON_IMPORTS = [
  "import polars as pl",
  "import pandas as pd",
  "import numpy as np",
  "import matplotlib.pyplot as plt",
  "import duckdb",
  "from load_table import load_table",
  "from query_sql import query_sql",
  "from save_table import save_table",
];

interface CodeCellProps {
  cell: CodeCellType;
  isActive: boolean;
  isExecuting: boolean;
  onFocus: () => void;
  onSourceChange: (source: string) => void;
  onExecute: () => void;
  onDelete: () => void;
  onMoveUp: () => void;
  onMoveDown: () => void;
  onAddCellBelow: (type: "code" | "markdown") => void;
  canMoveUp: boolean;
  canMoveDown: boolean;
  canDelete: boolean;
  kernelReady?: boolean;
}

export function CodeCell({
  cell,
  isActive,
  isExecuting,
  onFocus,
  onSourceChange,
  onExecute,
  onDelete,
  onMoveUp,
  onMoveDown,
  onAddCellBelow,
  canMoveUp,
  canMoveDown,
  canDelete,
  kernelReady = false,
}: CodeCellProps) {
  const { resolvedTheme } = useTheme();
  const editorRef = useRef<EditorView | null>(null);
  const [completionCache, setCompletionCache] = useState<Map<string, { matches: string[]; timestamp: number }>>(
    new Map()
  );

  // Kernel-based autocompletion
  const kernelAutocompletion = useMemo(() => {
    return autocompletion({
      override: [
        async (context: CompletionContext): Promise<CompletionResult | null> => {
          const word = context.matchBefore(/[\w.]+/);
          if (!word || (word.from === word.to && !context.explicit)) {
            return null;
          }

          const code = context.state.doc.toString();
          const cursorPos = context.pos;

          // Try kernel completion if ready
          if (kernelReady) {
            const cacheKey = `${code.substring(0, cursorPos)}`;
            const cached = completionCache.get(cacheKey);
            const now = Date.now();

            // Use cache if recent (5 seconds)
            if (cached && now - cached.timestamp < 5000) {
              return {
                from: word.from,
                options: cached.matches.map((match) => ({
                  label: match,
                  type: match.startsWith("_") ? "variable" : "property",
                })),
                validFor: /^[\w.]*$/,
              };
            }

            try {
              const result = await kernelComplete(code, cursorPos);
              if (result.matches && result.matches.length > 0) {
                // Cache results
                setCompletionCache((prev) => {
                  const newCache = new Map(prev);
                  newCache.set(cacheKey, { matches: result.matches, timestamp: now });
                  // Clean old entries
                  for (const [key, value] of newCache) {
                    if (now - value.timestamp > 30000) {
                      newCache.delete(key);
                    }
                  }
                  return newCache;
                });

                return {
                  from: result.cursor_start ?? word.from,
                  options: result.matches.map((match) => ({
                    label: match,
                    type: match.startsWith("_") ? "variable" : "property",
                  })),
                  validFor: /^[\w.]*$/,
                };
              }
            } catch {
              // Fall through to local completion
            }
          }

          // Fallback to local completion
          const options = [
            ...PYTHON_KEYWORDS.map((kw) => ({
              label: kw,
              type: "keyword" as const,
              boost: kw.startsWith(word.text) ? 2 : 0,
            })),
            ...PYTHON_BUILTINS.map((builtin) => ({
              label: builtin,
              type: "function" as const,
              boost: builtin.startsWith(word.text) ? 1 : 0,
            })),
          ];

          return {
            from: word.from,
            options,
            validFor: /^[\w.]*$/,
          };
        },
      ],
      activateOnTyping: true,
    });
  }, [kernelReady, completionCache]);

  // Custom keymap for execute
  const customKeymap = useMemo(() => {
    return keymap.of([
      {
        key: "Shift-Enter",
        run: () => {
          onExecute();
          return true;
        },
      },
      {
        key: "Ctrl-Enter",
        mac: "Cmd-Enter",
        run: () => {
          onExecute();
          return true;
        },
      },
    ]);
  }, [onExecute]);

  // Editor extensions
  const extensions = useMemo(
    () => [
      python(),
      kernelAutocompletion,
      customKeymap,
      EditorView.lineWrapping,
      EditorView.theme({
        "&": { fontSize: "14px" },
        ".cm-content": {
          fontFamily: "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace",
        },
        ".cm-gutters": { minWidth: "40px" },
        "&.cm-focused": { outline: "none" },
      }),
    ],
    [kernelAutocompletion, customKeymap]
  );

  function handleChange(value: string, viewUpdate: ViewUpdate) {
    onSourceChange(value);
    editorRef.current = viewUpdate.view;
  }

  return (
    <div
      className={cn(
        "group border rounded-lg overflow-hidden transition-colors",
        isActive ? "border-primary" : "border-border",
        isExecuting && "border-amber-500"
      )}
    >
      {/* Cell header */}
      <div className="flex items-center gap-2 px-2 py-1 bg-muted/50 border-b">
        <div className="w-16 text-xs text-muted-foreground font-mono">
          {cell.execution_count !== null ? `[${cell.execution_count}]` : "[ ]"}
        </div>

        <div className="flex-1" />

        {/* Cell toolbar */}
        <div className="flex items-center gap-1 opacity-0 group-hover:opacity-100 transition-opacity">
          <Button
            variant="ghost"
            size="icon"
            className="h-6 w-6"
            onClick={onExecute}
            disabled={isExecuting}
          >
            {isExecuting ? (
              <Loader2 className="h-3 w-3 animate-spin" />
            ) : (
              <Play className="h-3 w-3" />
            )}
          </Button>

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

      {/* Code input with CodeMirror */}
      <div className="bg-[hsl(var(--code-bg,var(--muted)))]" onClick={onFocus}>
        <CodeMirror
          value={cell.source}
          onChange={handleChange}
          extensions={extensions}
          theme={
            resolvedTheme === "tokyo-night"
              ? tokyoNight
              : resolvedTheme === "dark"
              ? oneDark
              : undefined
          }
          minHeight="40px"
          placeholder="# Enter Python code..."
          basicSetup={{
            lineNumbers: true,
            highlightActiveLineGutter: true,
            highlightActiveLine: true,
            foldGutter: false,
            dropCursor: true,
            allowMultipleSelections: true,
            indentOnInput: true,
            bracketMatching: true,
            closeBrackets: true,
            autocompletion: false, // We use our custom one
            rectangularSelection: true,
            crosshairCursor: false,
            highlightSelectionMatches: true,
          }}
          editable={!isExecuting}
        />
      </div>

      {/* Outputs */}
      {cell.outputs.length > 0 && (
        <div className="border-t">
          {cell.outputs.map((output, index) => (
            <CellOutput key={index} output={output} />
          ))}
        </div>
      )}
    </div>
  );
}
