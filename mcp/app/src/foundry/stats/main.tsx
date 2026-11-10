// Bootstrap of Foundry Cluster Stats (CAT-248): connect to the host, theme from
// the host context, render the tiles from open_cluster_stats' tool result.
import { App, applyDocumentTheme, applyHostStyleVariables, type McpUiHostContext } from "@modelcontextprotocol/ext-apps";
import { render } from "preact";
import { appBridge } from "../../bridge";
import "../../styles.css";
import { ClusterStats } from "./ClusterStats";
import { capacityOf, type Capacity } from "./model";
import "./stats.css";

const app = new App({ name: "foundry-cluster-stats", version: "1.0.0" }, { availableDisplayModes: ["inline"] });
const bridge = appBridge(app);
const root = document.getElementById("root");

function show(capacity: Capacity | null) {
  if (root) render(<ClusterStats bridge={bridge} capacity={capacity} />, root);
}

function theme(ctx: Partial<McpUiHostContext> | undefined) {
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
}

// Listeners go in before connect so the initial notifications are not missed.
app.addEventListener("toolresult", (r) => show(capacityOf(r.structuredContent)));
app.addEventListener("hostcontextchanged", (ctx) => theme(ctx));

show(null);
app
  .connect()
  .then(() => theme(app.getHostContext()))
  .catch(() => {
    if (root) render(<p class="error">Could not connect to the host.</p>, root);
  });
