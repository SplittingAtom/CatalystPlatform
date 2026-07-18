import { BANNER, fontStack, get } from "../lib.js";

/**
 * JupyterLab theme CSS: Catalyst tokens mapped onto the --jp-* variable
 * system. Ship it either way:
 *  - JupyterLab >= 4.2: drop into ~/.jupyter/custom/custom.css (how
 *    services/compute bakes it into container images), or
 *  - import from a theme extension's style/index.css.
 */
export function jupyterlabTheme(themeName, tokens) {
  const c = (name) => get(tokens, `color.${name}`);
  const isLight = themeName === "light";

  const vars = {
    // Layout surfaces: void -> panel -> raised
    "--jp-layout-color0": c("background"),
    "--jp-layout-color1": c("card"),
    "--jp-layout-color2": c("secondary"),
    "--jp-layout-color3": c("accent"),
    "--jp-layout-color4": c("accent"),
    "--jp-inverse-layout-color0": c("foreground"),
    "--jp-inverse-layout-color1": c("foreground"),
    "--jp-inverse-layout-color2": c("muted-foreground"),
    "--jp-inverse-layout-color3": c("muted-foreground"),
    "--jp-inverse-layout-color4": c("muted-foreground"),
    // UI + content text
    "--jp-ui-font-color0": c("foreground"),
    "--jp-ui-font-color1": c("foreground"),
    "--jp-ui-font-color2": c("muted-foreground"),
    "--jp-ui-font-color3": c("muted-foreground"),
    "--jp-ui-inverse-font-color0": c("background"),
    "--jp-ui-inverse-font-color1": c("background"),
    "--jp-content-font-color0": c("foreground"),
    "--jp-content-font-color1": c("foreground"),
    "--jp-content-font-color2": c("muted-foreground"),
    "--jp-content-font-color3": c("muted-foreground"),
    "--jp-content-link-color": c("primary"),
    // Brand + semantic status
    "--jp-brand-color0": c("primary"),
    "--jp-brand-color1": c("primary"),
    "--jp-brand-color2": c("accent-foreground"),
    "--jp-brand-color3": c("accent"),
    "--jp-accent-color0": get(tokens, "status.success"),
    "--jp-accent-color1": get(tokens, "status.success"),
    "--jp-warn-color0": get(tokens, "status.warning"),
    "--jp-warn-color1": get(tokens, "status.warning"),
    "--jp-error-color0": get(tokens, "status.error"),
    "--jp-error-color1": get(tokens, "status.error"),
    "--jp-success-color0": get(tokens, "status.success"),
    "--jp-success-color1": get(tokens, "status.success"),
    "--jp-info-color0": get(tokens, "status.info"),
    "--jp-info-color1": get(tokens, "status.info"),
    // Borders
    "--jp-border-color0": c("border"),
    "--jp-border-color1": c("border"),
    "--jp-border-color2": c("border"),
    "--jp-border-color3": c("border"),
    // Cells + editor
    "--jp-cell-editor-background": c("card"),
    "--jp-cell-editor-border-color": c("border"),
    "--jp-cell-editor-active-background": c("card"),
    "--jp-cell-editor-active-border-color": c("ring"),
    "--jp-cell-prompt-not-active-font-color": c("muted-foreground"),
    "--jp-notebook-multiselected-color": c("accent"),
    "--jp-editor-selected-background": get(tokens, "syntax.editor.selection"),
    "--jp-editor-selected-focused-background": get(tokens, "syntax.editor.selection"),
    "--jp-editor-cursor-color": get(tokens, "syntax.editor.cursor"),
    // Code mirror syntax inside notebooks
    "--jp-mirror-editor-keyword-color": get(tokens, "syntax.keyword"),
    "--jp-mirror-editor-operator-color": get(tokens, "syntax.operator"),
    "--jp-mirror-editor-comment-color": get(tokens, "syntax.comment"),
    "--jp-mirror-editor-string-color": get(tokens, "syntax.string"),
    "--jp-mirror-editor-number-color": get(tokens, "syntax.number"),
    "--jp-mirror-editor-variable-color": get(tokens, "syntax.variable"),
    "--jp-mirror-editor-variable-2-color": get(tokens, "syntax.variable-def"),
    "--jp-mirror-editor-property-color": get(tokens, "syntax.property"),
    "--jp-mirror-editor-def-color": get(tokens, "syntax.function"),
    "--jp-mirror-editor-atom-color": get(tokens, "syntax.constant"),
    "--jp-mirror-editor-meta-color": get(tokens, "syntax.meta"),
    "--jp-mirror-editor-error-color": get(tokens, "syntax.invalid"),
    "--jp-mirror-editor-link-color": get(tokens, "syntax.link"),
    "--jp-mirror-editor-tag-color": get(tokens, "syntax.type"),
    // Toolbars, inputs, chrome
    "--jp-toolbar-background": c("card"),
    "--jp-toolbar-border-color": c("border"),
    "--jp-input-background": c("secondary"),
    "--jp-input-border-color": c("input"),
    "--jp-input-active-border-color": c("ring"),
    "--jp-input-active-box-shadow-color": "transparent",
    "--jp-rendermime-table-row-hover-background": c("accent"),
    "--jp-dialog-background": isLight ? "rgba(10, 14, 26, 0.25)" : "rgba(0, 0, 0, 0.6)",
    "--jp-scrollbar-background-color": c("background"),
    "--jp-scrollbar-thumb-color": c("muted-foreground"),
    // Typography
    "--jp-ui-font-family": fontStack(get(tokens, "font.sans")),
    "--jp-content-font-family": fontStack(get(tokens, "font.sans")),
    "--jp-code-font-family": fontStack(get(tokens, "font.mono")),
    "--jp-border-radius": get(tokens, "radius.base"),
  };

  const body = Object.entries(vars)
    .map(([name, value]) => `  ${name}: ${value};`)
    .join("\n");

  return `/* ${BANNER}
 * Catalyst ${themeName} theme for JupyterLab.
 * JupyterLab >= 4.2: install as ~/.jupyter/custom/custom.css
 * Theme extension: import from style/index.css
 */
:root,
body[data-jp-theme-name] {
${body}
}

body {
  --jp-theme-light: ${isLight ? "'true'" : "'false'"};
}
`;
}
