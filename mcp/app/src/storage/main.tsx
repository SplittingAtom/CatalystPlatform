// Bootstrap of Catalyst Storage (CAT-248): connect to the host, theme from the
// host context, hand the app open_storage's guarded result and render.
import { App, applyDocumentTheme, applyHostStyleVariables, type McpUiHostContext } from "@modelcontextprotocol/ext-apps";
import { render } from "preact";
import { appBridge } from "../bridge";
import "../styles.css";
import { openedStorageOf } from "./model";
import { Storage, type Incoming } from "./Storage";
import "./storage.css";

const app = new App({ name: "catalyst-storage", version: "1.0.0" }, { availableDisplayModes: ["inline"] });
const bridge = appBridge(app);
const root = document.getElementById("root");
let seq = 0;

function show(incoming: Incoming | null) {
  if (root) render(<Storage bridge={bridge} incoming={incoming} />, root);
}

function theme(ctx: Partial<McpUiHostContext> | undefined) {
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
}

// Listeners go in before connect so the initial notifications are not missed.
app.addEventListener("toolresult", (r) => {
  const view = openedStorageOf(r.structuredContent);
  if (view) show({ seq: ++seq, view });
});
app.addEventListener("hostcontextchanged", (ctx) => theme(ctx));

show(null);
app
  .connect()
  .then(() => theme(app.getHostContext()))
  .catch(() => {
    if (root) render(<p class="error">Could not connect to the host.</p>, root);
  });
