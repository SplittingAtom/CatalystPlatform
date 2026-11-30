// Bootstrap of the Application Picker (CAT-250): connect to the host, theme
// from the host context, render the list from open_application_picker's result.
import { App, applyDocumentTheme, applyHostStyleVariables, type McpUiHostContext } from "@modelcontextprotocol/ext-apps";
import { render } from "preact";
import { foundryBridge } from "../bridge";
import "../../styles.css";
import "./apps.css";
import { ApplicationPicker } from "./ApplicationPicker";
import { openedOf, type Opened } from "./model";

const app = new App({ name: "application-picker", version: "1.0.0" }, { availableDisplayModes: ["inline"] });
const bridge = foundryBridge(app);
const root = document.getElementById("root");

function show(opened: Opened | null) {
  if (root) render(<ApplicationPicker bridge={bridge} opened={opened} />, root);
}

function theme(ctx: Partial<McpUiHostContext> | undefined) {
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
}

// Listeners go in before connect so the initial notifications are not missed.
app.addEventListener("toolresult", (r) => {
  const opened = openedOf(r.structuredContent);
  if (opened) show(opened);
  else if (root) render(<p class="error">The host sent a result this app cannot read.</p>, root);
});
app.addEventListener("hostcontextchanged", (ctx) => theme(ctx));

show(null);
app
  .connect()
  .then(() => theme(app.getHostContext()))
  .catch(() => {
    if (root) render(<p class="error">Could not connect to the host.</p>, root);
  });
