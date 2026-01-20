"use client";

import { useMemo } from "react";
import CodeMirror from "@uiw/react-codemirror";
import { sql } from "@codemirror/lang-sql";
import { python } from "@codemirror/lang-python";
import { json } from "@codemirror/lang-json";
import { yaml } from "@codemirror/lang-yaml";
import { javascript } from "@codemirror/lang-javascript";
import { markdown } from "@codemirror/lang-markdown";
import { xml } from "@codemirror/lang-xml";
import { StreamLanguage } from "@codemirror/language";
import { shell } from "@codemirror/legacy-modes/mode/shell";
import { toml } from "@codemirror/legacy-modes/mode/toml";
import { EditorView } from "@codemirror/view";
import { useTheme } from "next-themes";
import type { GistLanguage } from "@/types/gists";

interface GistCodeEditorProps {
  value: string;
  language: GistLanguage;
  onChange?: (value: string) => void;
  readOnly?: boolean;
}

const getLanguageExtension = (language: GistLanguage) => {
  switch (language) {
    case "sql":
      return sql();
    case "python":
      return python();
    case "json":
      return json();
    case "yaml":
      return yaml();
    case "javascript":
      return javascript();
    case "typescript":
      return javascript({ typescript: true });
    case "markdown":
      return markdown();
    case "xml":
      return xml();
    case "bash":
      return StreamLanguage.define(shell);
    case "toml":
      return StreamLanguage.define(toml);
    case "csv":
    case "text":
    default:
      return [];
  }
};

export function GistCodeEditor({
  value,
  language,
  onChange,
  readOnly = false,
}: GistCodeEditorProps) {
  const { resolvedTheme } = useTheme();

  const extensions = useMemo(() => {
    const langExt = getLanguageExtension(language);
    const exts = [
      EditorView.lineWrapping,
      ...(Array.isArray(langExt) ? langExt : [langExt]),
    ];
    return exts;
  }, [language]);

  const theme = resolvedTheme === "dark" || resolvedTheme === "tokyo-night"
    ? "dark"
    : "light";

  return (
    <CodeMirror
      value={value}
      height="100%"
      extensions={extensions}
      onChange={readOnly ? undefined : onChange}
      editable={!readOnly}
      theme={theme}
      basicSetup={{
        lineNumbers: true,
        highlightActiveLineGutter: !readOnly,
        highlightActiveLine: !readOnly,
        foldGutter: true,
        dropCursor: !readOnly,
        allowMultipleSelections: !readOnly,
        indentOnInput: !readOnly,
        bracketMatching: true,
        closeBrackets: !readOnly,
        autocompletion: !readOnly,
        rectangularSelection: !readOnly,
        crosshairCursor: false,
        highlightSelectionMatches: true,
        closeBracketsKeymap: !readOnly,
        searchKeymap: true,
        foldKeymap: true,
        completionKeymap: !readOnly,
        lintKeymap: false,
      }}
      className="h-full text-sm"
    />
  );
}
