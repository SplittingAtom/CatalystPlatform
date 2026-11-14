// Bootstrap of Lake Query (CAT-242): connect to the host, theme from the host
// context, hand the editor whatever the host sends (tool result or re-filled
// tool input) and render.
import { App, applyDocumentTheme, applyHostStyleVariables, type McpUiHostContext } from "@modelcontextprotocol/ext-apps";
import { render } from "preact";
import { appBridge } from "../bridge";
import "../styles.css";
import { openedOf, toolInputSql } from "./model";
import { Query, type Incoming } from "./Query";
import "./query.css";
import { applyFrameSizing, frameSizing } from "./sizing";

const app = new App({ name: "lake-query", version: "1.0.0" }, { availableDisplayModes: ["inline", "fullscreen"] });
const bridge = appBridge(app);
const root = document.getElementById("root");
let seq = 0;

function show(incoming: Incoming | null) {
  if (root) render(<Query bridge={bridge} incoming={incoming} />, root);
}

function theme(ctx: Partial<McpUiHostContext> | undefined) {
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
}

// The SDK merges each change into the full context, so size from that.
function size() {
  applyFrameSizing(document.documentElement, frameSizing(app.getHostContext()));
}

// Listeners go in before connect so the initial notifications are not missed.
app.addEventListener("toolresult", (r) => {
  const opened = openedOf(r.structuredContent);
  if (opened) show({ seq: ++seq, opened });
});
app.addEventListener("toolinput", (p) => {
  const sql = toolInputSql(p.arguments);
  if (sql !== null) show({ seq: ++seq, opened: { sql } });
});
app.addEventListener("hostcontextchanged", (ctx) => {
  theme(ctx);
  size();
});

show(null);
app
  .connect()
  .then(() => {
    theme(app.getHostContext());
    size();
  })
  .catch(() => {
    if (root) render(<p class="error">Could not connect to the host.</p>, root);
  });
