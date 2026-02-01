import { EditorView } from "@codemirror/view";
import { Extension } from "@codemirror/state";
import { HighlightStyle, syntaxHighlighting } from "@codemirror/language";
import { tags as t } from "@lezer/highlight";

// Tokyo Night color palette
const colors = {
  bg: "#1a1b26",
  bgDark: "#16161e",
  bgHighlight: "#24283b",
  fg: "#a9b1d6",
  fgDark: "#787c99",
  blue: "#7aa2f7",
  cyan: "#7dcfff",
  teal: "#0db9d7",
  green: "#9ece6a",
  purple: "#bb9af7",
  orange: "#ff9e64",
  red: "#f7768e",
  yellow: "#e0af68",
  comment: "#565f89",
  selection: "#515c7e4d",
  cursor: "#c0caf5",
  activeLine: "#1e202e",
  border: "#101014",
};

// Tokyo Night editor theme
const tokyoNightTheme = EditorView.theme(
  {
    "&": {
      color: colors.fg,
      backgroundColor: colors.bg,
    },
    ".cm-content": {
      caretColor: colors.cursor,
    },
    ".cm-cursor, .cm-dropCursor": {
      borderLeftColor: colors.cursor,
    },
    "&.cm-focused > .cm-scroller > .cm-selectionLayer .cm-selectionBackground, .cm-selectionBackground, .cm-content ::selection":
      {
        backgroundColor: colors.selection,
      },
    ".cm-panels": {
      backgroundColor: colors.bgDark,
      color: colors.fg,
    },
    ".cm-panels.cm-panels-top": {
      borderBottom: `1px solid ${colors.border}`,
    },
    ".cm-panels.cm-panels-bottom": {
      borderTop: `1px solid ${colors.border}`,
    },
    ".cm-searchMatch": {
      backgroundColor: colors.bgHighlight,
      outline: `1px solid ${colors.blue}`,
    },
    ".cm-searchMatch.cm-searchMatch-selected": {
      backgroundColor: colors.selection,
    },
    ".cm-activeLine": {
      backgroundColor: colors.activeLine,
    },
    ".cm-selectionMatch": {
      backgroundColor: colors.bgHighlight,
    },
    "&.cm-focused .cm-matchingBracket, &.cm-focused .cm-nonmatchingBracket": {
      backgroundColor: colors.bgHighlight,
      outline: `1px solid ${colors.blue}`,
    },
    ".cm-gutters": {
      backgroundColor: colors.bgDark,
      color: colors.fgDark,
      border: "none",
      borderRight: `1px solid ${colors.border}`,
    },
    ".cm-activeLineGutter": {
      backgroundColor: colors.activeLine,
      color: colors.fg,
    },
    ".cm-foldPlaceholder": {
      backgroundColor: "transparent",
      border: "none",
      color: colors.fgDark,
    },
    ".cm-tooltip": {
      border: `1px solid ${colors.border}`,
      backgroundColor: colors.bgDark,
      color: colors.fg,
    },
    ".cm-tooltip .cm-tooltip-arrow:before": {
      borderTopColor: "transparent",
      borderBottomColor: "transparent",
    },
    ".cm-tooltip .cm-tooltip-arrow:after": {
      borderTopColor: colors.bgDark,
      borderBottomColor: colors.bgDark,
    },
    ".cm-tooltip-autocomplete": {
      "& > ul > li[aria-selected]": {
        backgroundColor: colors.bgHighlight,
        color: colors.fg,
      },
    },
    // Autocomplete styling
    ".cm-completionLabel": {
      color: colors.fg,
    },
    ".cm-completionDetail": {
      color: colors.fgDark,
    },
    ".cm-completionMatchedText": {
      color: colors.blue,
      fontWeight: "bold",
      textDecoration: "none",
    },
    // Linting styles
    ".cm-lintRange-error": {
      backgroundImage: "none",
      textDecoration: "underline wavy",
      textDecorationColor: colors.red,
      textUnderlineOffset: "3px",
    },
    ".cm-lintRange-warning": {
      backgroundImage: "none",
      textDecoration: "underline wavy",
      textDecorationColor: colors.yellow,
      textUnderlineOffset: "3px",
    },
    ".cm-lint-marker-error": {
      content: '""',
      width: "6px",
      height: "6px",
      borderRadius: "50%",
      backgroundColor: colors.red,
      display: "inline-block",
    },
    ".cm-lint-marker-warning": {
      content: '""',
      width: "6px",
      height: "6px",
      borderRadius: "50%",
      backgroundColor: colors.yellow,
      display: "inline-block",
    },
    ".cm-tooltip-lint": {
      backgroundColor: colors.bgDark,
      border: `1px solid ${colors.border}`,
      borderRadius: "4px",
      padding: "4px 8px",
      fontSize: "12px",
      color: colors.fg,
    },
    ".cm-panel.cm-panel-lint": {
      backgroundColor: colors.bgDark,
      borderTop: `1px solid ${colors.border}`,
    },
    ".cm-panel.cm-panel-lint ul": {
      maxHeight: "150px",
    },
    ".cm-panel.cm-panel-lint [aria-selected]": {
      backgroundColor: colors.bgHighlight,
    },
  },
  { dark: true }
);

// Tokyo Night syntax highlighting
const tokyoNightHighlightStyle = HighlightStyle.define([
  // Comments
  { tag: t.comment, color: colors.comment, fontStyle: "italic" },
  { tag: t.lineComment, color: colors.comment, fontStyle: "italic" },
  { tag: t.blockComment, color: colors.comment, fontStyle: "italic" },

  // Keywords
  { tag: t.keyword, color: colors.purple },
  { tag: t.controlKeyword, color: colors.purple },
  { tag: t.operatorKeyword, color: colors.purple },
  { tag: t.definitionKeyword, color: colors.purple },
  { tag: t.moduleKeyword, color: colors.purple },

  // Operators
  { tag: t.operator, color: colors.cyan },
  { tag: t.compareOperator, color: colors.cyan },
  { tag: t.arithmeticOperator, color: colors.cyan },
  { tag: t.logicOperator, color: colors.cyan },

  // Strings
  { tag: t.string, color: colors.green },
  { tag: t.special(t.string), color: colors.green },

  // Numbers
  { tag: t.number, color: colors.orange },
  { tag: t.integer, color: colors.orange },
  { tag: t.float, color: colors.orange },

  // Variables and identifiers
  { tag: t.variableName, color: colors.fg },
  { tag: t.definition(t.variableName), color: colors.blue },
  { tag: t.propertyName, color: colors.cyan },
  { tag: t.definition(t.propertyName), color: colors.cyan },

  // Functions
  { tag: t.function(t.variableName), color: colors.blue },
  { tag: t.definition(t.function(t.variableName)), color: colors.blue },

  // Types
  { tag: t.typeName, color: colors.teal },
  { tag: t.className, color: colors.teal },
  { tag: t.namespace, color: colors.fg },

  // Constants and booleans
  { tag: t.bool, color: colors.orange },
  { tag: t.null, color: colors.orange },
  { tag: t.constant(t.variableName), color: colors.orange },

  // Punctuation
  { tag: t.punctuation, color: colors.fgDark },
  { tag: t.separator, color: colors.fgDark },
  { tag: t.bracket, color: colors.fgDark },
  { tag: t.angleBracket, color: colors.fgDark },
  { tag: t.squareBracket, color: colors.fgDark },
  { tag: t.paren, color: colors.fgDark },
  { tag: t.brace, color: colors.fgDark },

  // Special
  { tag: t.meta, color: colors.yellow },
  { tag: t.invalid, color: colors.red },
  { tag: t.escape, color: colors.cyan },
  { tag: t.regexp, color: colors.red },
  { tag: t.tagName, color: colors.red },
  { tag: t.attributeName, color: colors.purple },
  { tag: t.attributeValue, color: colors.green },

  // Strong and emphasis
  { tag: t.strong, fontWeight: "bold" },
  { tag: t.emphasis, fontStyle: "italic" },
  { tag: t.heading, color: colors.blue, fontWeight: "bold" },
  { tag: t.link, color: colors.cyan, textDecoration: "underline" },
]);

// Combine theme and highlighting
export const tokyoNight: Extension = [
  tokyoNightTheme,
  syntaxHighlighting(tokyoNightHighlightStyle),
];
