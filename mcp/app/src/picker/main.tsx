// Bootstrap of the Lakehouse Picker (CAT-241): connect to the host, theme from
// the host context, render the tree from open_lakehouse_picker's tool result.
import { App, applyDocumentTheme, applyHostStyleVariables, type McpUiHostContext } from "@modelcontextprotocol/ext-apps";
import { render } from "preact";
import { catalogsOf, type Catalog } from "../model";
import "../styles.css";
import { Picker } from "./Picker";
import "./picker.css";
import "./drag.css";
import { pickerBridge } from "./pickerBridge";

const app = new App({ name: "lakehouse-picker", version: "1.0.0" }, { availableDisplayModes: ["inline"] });
const bridge = pickerBridge(app);
const root = document.getElementById("root");

function show(catalogs: Catalog[] | null) {
  if (root) render(<Picker bridge={bridge} catalogs={catalogs} />, root);
}

function theme(ctx: Partial<McpUiHostContext> | undefined) {
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
}

// Listeners go in before connect so the initial notifications are not missed.
app.addEventListener("toolresult", (r) => show(catalogsOf(r.structuredContent)));
app.addEventListener("hostcontextchanged", (ctx) => theme(ctx));

show(null);
app
  .connect()
  .then(() => theme(app.getHostContext()))
  .catch(() => {
    if (root) render(<p class="error">Could not connect to the host.</p>, root);
  });
