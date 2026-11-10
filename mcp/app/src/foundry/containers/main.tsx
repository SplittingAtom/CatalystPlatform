// Bootstrap of Foundry Containers (CAT-248): connect to the host, theme from
// the host context, render the table from open_containers' tool result.
import { App, applyDocumentTheme, applyHostStyleVariables, type McpUiHostContext } from "@modelcontextprotocol/ext-apps";
import { render } from "preact";
import { appBridge } from "../../bridge";
import "../../styles.css";
import { Containers } from "./Containers";
import "./containers.css";
import { containersOf, type Listing } from "./model";

const app = new App({ name: "foundry-containers", version: "1.0.0" }, { availableDisplayModes: ["inline"] });
const bridge = appBridge(app);
const root = document.getElementById("root");

function show(listing: Listing | null) {
  if (root) render(<Containers bridge={bridge} listing={listing} />, root);
}

function theme(ctx: Partial<McpUiHostContext> | undefined) {
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
}

// Listeners go in before connect so the initial notifications are not missed.
app.addEventListener("toolresult", (r) => show(containersOf(r.structuredContent)));
app.addEventListener("hostcontextchanged", (ctx) => theme(ctx));

show(null);
app
  .connect()
  .then(() => theme(app.getHostContext()))
  .catch(() => {
    if (root) render(<p class="error">Could not connect to the host.</p>, root);
  });
