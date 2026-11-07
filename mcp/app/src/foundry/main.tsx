// Bootstrap of the Workspace Picker: connect to the host, theme from the host
// context, render the tree from open_workspace_picker's tool result.
import { App, applyDocumentTheme, applyHostStyleVariables, type McpUiHostContext } from "@modelcontextprotocol/ext-apps";
import { render } from "preact";
import { foundryBridge } from "./bridge";
import "./foundry.css";
import "../styles.css";
import "../picker/picker.css";
import { workspacesOf, type Workspace } from "./model";
import { WorkspacePicker } from "./WorkspacePicker";

const app = new App({ name: "workspace-picker", version: "1.0.0" }, { availableDisplayModes: ["inline"] });
const bridge = foundryBridge(app);
const root = document.getElementById("root");

function show(workspaces: Workspace[] | null) {
  if (root) render(<WorkspacePicker bridge={bridge} workspaces={workspaces} />, root);
}

function theme(ctx: Partial<McpUiHostContext> | undefined) {
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
}

app.addEventListener("toolresult", (r) => show(workspacesOf(r.structuredContent)));
app.addEventListener("hostcontextchanged", (ctx) => theme(ctx));

show(null);
app
  .connect()
  .then(() => theme(app.getHostContext()))
  .catch(() => {
    if (root) render(<p class="error">Could not connect to the host.</p>, root);
  });
