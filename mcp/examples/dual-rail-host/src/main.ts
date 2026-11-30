// Sample MCP Apps host (CAT-241/242): the Lakehouse Picker in the left rail,
// Lake Query in the middle, and the routing rule between them —
//   picker click → ui/message `` `c.n.t` ``
//   if routing is on and Lake Query is open: tool-input {sql: <its context sql> + identifier}
//   else: insert into the composer.
// Lake Query publishes its editor SQL via ui/update-model-context; that is the
// only state the host needs to route. Everything else is the standard ext-apps
// host flow, trimmed from examples/basic-host.
import {
  AppBridge,
  PostMessageTransport,
  RESOURCE_MIME_TYPE,
  getToolUiResourceUri,
  type McpUiMessageRequest,
  type McpUiUpdateModelContextRequest,
} from "@modelcontextprotocol/ext-apps/app-bridge";
import { Client, StreamableHTTPClientTransport, type CallToolResult, type Tool } from "@modelcontextprotocol/client";
import { HOST_STYLE_VARIABLES } from "./host-styles";

const IMPLEMENTATION = { name: "Catalyst dual-rail sample host", version: "1.0.0" };
const SANDBOX_URL = `${location.protocol}//${location.hostname}:${Number(location.port || 80) + 1}/sandbox.html`;
const MCP_URL = new URL("/mcp", location.href);

const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
const statusEl = $("status"); const logEl = $<HTMLPreElement>("log"); const composer = $<HTMLTextAreaElement>("composer");
const routeToggle = $<HTMLInputElement>("route");

function log(line: string) {
  const at = new Date().toLocaleTimeString();
  logEl.textContent = `${at}  ${line}\n${logEl.textContent ?? ""}`.slice(0, 20_000);
  console.log("[HOST]", line);
}

type Theme = "light" | "dark";
let theme: Theme = matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
const bridges: AppBridge[] = [];
function applyTheme(next: Theme) {
  theme = next;
  document.documentElement.dataset.theme = next;
  for (const b of bridges) b.sendHostContextChange({ theme: next });
}

// ---- server ---------------------------------------------------------------
const client = new Client(IMPLEMENTATION);
let tools = new Map<string, Tool>();

async function connect() {
  await client.connect(new StreamableHTTPClientTransport(MCP_URL));
  const list = await client.listTools();
  tools = new Map(list.tools.map((t) => [t.name, t]));
  statusEl.textContent = `Connected: ${client.getServerVersion()?.name ?? MCP_URL.href} (${tools.size} tools)`;
}

async function readTemplate(uri: string): Promise<string> {
  const res = await client.readResource({ uri });
  const content = res.contents[0];
  if (!content || content.mimeType !== RESOURCE_MIME_TYPE) throw new Error(`${uri}: not an MCP App template`);
  return "blob" in content ? atob(content.blob as string) : (content.text as string);
}

// ---- one app in one iframe ----------------------------------------------
interface Mounted {
  bridge: AppBridge;
  /** The app's latest model context (Lake Query publishes {sql, status, …}). */
  context: Record<string, unknown> | null;
}

function loadSandbox(iframe: HTMLIFrameElement): Promise<void> {
  iframe.setAttribute("sandbox", "allow-scripts allow-same-origin allow-forms");
  const ready = new Promise<void>((resolve) => {
    const listener = ({ source, data }: MessageEvent) => {
      if (source === iframe.contentWindow && data?.method === "ui/notifications/sandbox-proxy-ready") {
        window.removeEventListener("message", listener);
        resolve();
      }
    };
    window.addEventListener("message", listener);
  });
  iframe.src = SANDBOX_URL;
  return ready;
}

async function mount(iframe: HTMLIFrameElement, toolName: string, input: Record<string, unknown>, onMessage: (m: McpUiMessageRequest["params"]) => void): Promise<Mounted> {
  const tool = tools.get(toolName);
  if (!tool) throw new Error(`${toolName} is not served (is the MCP server new enough?)`);
  const uri = getToolUiResourceUri(tool);
  if (!uri) throw new Error(`${toolName} carries no ui resource`);

  const caps = client.getServerCapabilities();
  const bridge = new AppBridge(client, IMPLEMENTATION, { serverTools: caps?.tools, serverResources: caps?.resources, updateModelContext: { text: {} } }, {
    hostContext: { theme, platform: "web", styles: { variables: HOST_STYLE_VARIABLES }, containerDimensions: { height: Math.max(1, iframe.clientHeight) }, displayMode: "inline", availableDisplayModes: ["inline"] },
  });
  const mounted: Mounted = { bridge, context: null };
  bridge.onmessage = async (params) => { onMessage(params); return {}; };
  bridge.onupdatemodelcontext = async (params: McpUiUpdateModelContextRequest["params"]) => {
    mounted.context = (params.structuredContent as Record<string, unknown> | undefined) ?? null;
    const text = params.content?.find((c) => c.type === "text") as { text?: string } | undefined;
    log(`${toolName} context: ${(text?.text ?? "").split("\n")[0]}`);
    return {};
  };
  bridge.onsizechange = async () => {}; // the rails own their size
  bridge.onrequestdisplaymode = async () => ({ mode: "inline" });
  bridge.onopenlink = async () => ({});
  bridges.push(bridge);

  const initialized = new Promise<void>((resolve) => { bridge.oninitialized = () => resolve(); });
  await loadSandbox(iframe);
  await bridge.connect(new PostMessageTransport(iframe.contentWindow!, iframe.contentWindow!));
  const html = await readTemplate(uri);
  await bridge.sendSandboxResourceReady({ html });
  await initialized;
  log(`${toolName}: app initialized, calling the tool`);
  bridge.sendToolInput({ arguments: input });
  client.callTool({ name: toolName, arguments: input }).then(
    (result) => bridge.sendToolResult(result as CallToolResult),
    (err) => bridge.sendToolCancelled({ reason: err instanceof Error ? err.message : String(err) }),
  );
  return mounted;
}

// ---- the routing rule -----------------------------------------------------
let query: Mounted | null = null;

function textOf(m: McpUiMessageRequest["params"]): string {
  return (m.content as { type: string; text?: string }[]).filter((c) => c.type === "text").map((c) => c.text ?? "").join("");
}

function insertIntoComposer(text: string) {
  const sep = composer.value && !composer.value.endsWith(" ") && !composer.value.endsWith("\n") ? " " : "";
  composer.value += sep + text;
  log(`composer ← ${text}`);
}

function routePickerClick(m: McpUiMessageRequest["params"]) {
  const text = textOf(m); // exactly `` `catalog.namespace.table` `` (CAT-241)
  const current = typeof query?.context?.sql === "string" ? (query.context.sql as string) : null;
  if (routeToggle.checked && query && current !== null) {
    // Into the editor the identifier goes bare: DuckDB has no backtick quoting.
    const identifier = text.replace(/^`|`$/g, "");
    const sql = current.trim() === "" ? identifier : `${current.replace(/\s+$/, "")} ${identifier}`;
    query.bridge.sendToolInput({ arguments: { sql } });
    log(`Lake Query ← tool-input {sql: "${sql.length > 80 ? sql.slice(0, 80) + "…" : sql}"}`);
    return;
  }
  insertIntoComposer(text);
}

// ---- boot -----------------------------------------------------------------
applyTheme(theme);
$("theme").addEventListener("click", () => applyTheme(theme === "dark" ? "light" : "dark"));

connect()
  .then(async () => {
    const [picker, lakeQuery] = await Promise.all([
      mount($("picker"), "open_lakehouse_picker", {}, routePickerClick),
      mount($("query"), "open_lake_query", {}, (m) => insertIntoComposer(textOf(m))),
    ]);
    void picker;
    query = lakeQuery;
    log("both apps mounted; click a name in the picker");
  })
  .catch((err) => {
    statusEl.textContent = `Failed: ${err instanceof Error ? err.message : String(err)}`;
    log(String(err));
  });
