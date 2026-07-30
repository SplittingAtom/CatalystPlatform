"use client";

import { useEffect, useMemo, useState } from "react";
import CodeMirror from "@uiw/react-codemirror";
import { StreamLanguage } from "@codemirror/language";
import { dockerFile } from "@codemirror/legacy-modes/mode/dockerfile";
import { shell } from "@codemirror/legacy-modes/mode/shell";
import { EditorView } from "@codemirror/view";
import { cn } from "./lib/cn";

export type CodeEditorLanguage = "dockerfile" | "shell" | "text";

export interface CodeEditorProps {
  value: string;
  onChange?: (value: string) => void;
  /** Language for syntax highlighting. Defaults to plain text. */
  language?: CodeEditorLanguage;
  readOnly?: boolean;
  placeholder?: string;
  /** CSS height for the editor viewport (e.g. "16rem"). Default 16rem. */
  height?: string;
  className?: string;
  "aria-label"?: string;
}

const languageExtension = (language: CodeEditorLanguage) => {
  switch (language) {
    case "dockerfile":
      return [StreamLanguage.define(dockerFile)];
    case "shell":
      return [StreamLanguage.define(shell)];
    default:
      return [];
  }
};

/**
 * Map the Catalyst theme classes stamped on <html> (see ThemeToggle) to the
 * CodeMirror light/dark scheme. Exported for tests.
 */
export function resolveEditorTheme(classList: Iterable<string>): "light" | "dark" {
  for (const cls of classList) {
    if (cls === "dark" || cls === "tokyo-night") return "dark";
    if (cls === "light") return "light";
  }
  // No theme class → the app default is dark (readTheme falls back to dark).
  return "dark";
}

/** Track the <html> theme class so the editor follows the ThemeToggle live. */
function useCatalystEditorTheme(): "light" | "dark" {
  const [theme, setTheme] = useState<"light" | "dark">("dark");
  useEffect(() => {
    const el = document.documentElement;
    const sync = () => setTheme(resolveEditorTheme(el.classList));
    sync();
    const observer = new MutationObserver(sync);
    observer.observe(el, { attributes: true, attributeFilter: ["class"] });
    return () => observer.disconnect();
  }, []);
  return theme;
}

/**
 * Shared CodeMirror 6 editor for the Catalyst apps (WS spec bff58c60).
 *
 * First consumer is the Foundry Containers Dockerfile flow; the language
 * prop leaves room for other file types later.
 */
export function CodeEditor({
  value,
  onChange,
  language = "text",
  readOnly = false,
  placeholder,
  height = "16rem",
  className,
  "aria-label": ariaLabel,
}: CodeEditorProps) {
  const theme = useCatalystEditorTheme();

  const extensions = useMemo(
    () => [EditorView.lineWrapping, ...languageExtension(language)],
    [language],
  );

  return (
    <div
      className={cn(
        "overflow-hidden rounded-md border bg-background font-mono text-sm",
        className,
      )}
      aria-label={ariaLabel}
    >
      <CodeMirror
        value={value}
        height={height}
        extensions={extensions}
        onChange={readOnly ? undefined : onChange}
        editable={!readOnly}
        theme={theme}
        placeholder={placeholder}
        basicSetup={{
          lineNumbers: true,
          highlightActiveLineGutter: !readOnly,
          highlightActiveLine: !readOnly,
          foldGutter: false,
          dropCursor: !readOnly,
          allowMultipleSelections: !readOnly,
          indentOnInput: !readOnly,
          bracketMatching: true,
          closeBrackets: !readOnly,
          autocompletion: false,
          rectangularSelection: !readOnly,
          crosshairCursor: false,
          highlightSelectionMatches: true,
          searchKeymap: true,
          lintKeymap: false,
        }}
      />
    </div>
  );
}
