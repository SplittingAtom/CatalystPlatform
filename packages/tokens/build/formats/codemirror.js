import { get } from "../lib.js";

const EDITOR_KEYS = [
  "background",
  "foreground",
  "cursor",
  "selection",
  "active-line",
  "gutter-background",
  "gutter-foreground",
  "highlight-background",
  "panel-background",
  "border",
];

const SYNTAX_KEYS = [
  "comment",
  "keyword",
  "operator",
  "string",
  "number",
  "variable",
  "variable-def",
  "property",
  "function",
  "type",
  "constant",
  "punctuation",
  "meta",
  "invalid",
  "heading",
  "link",
];

const camel = (name) => name.replace(/-(\w)/g, (_, ch) => ch.toUpperCase());

/**
 * CodeMirror 6 palette JSON. Apps build their EditorView.theme /
 * HighlightStyle from this (see ui tokyo-night-theme.ts for the shape) so
 * the tokens package carries no CodeMirror dependency.
 */
export function codemirrorPalette(tokens) {
  const editor = {};
  for (const key of EDITOR_KEYS) {
    editor[camel(key)] = get(tokens, `syntax.editor.${key}`);
  }
  const syntax = {};
  for (const key of SYNTAX_KEYS) {
    syntax[camel(key)] = get(tokens, `syntax.${key}`);
  }
  return { editor, syntax };
}
