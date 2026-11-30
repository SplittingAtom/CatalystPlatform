// Pure model of the Lakehouse Explorer: data shapes returned by the server's
// spec-owned tools (spec M10/M12) and the two messages the app sends the host
// (spec M11). No DOM, no bridge: unit-testable.

export type Kind = "table" | "view";

export interface Catalog {
  name: string;
  namespace_count: number;
}

export interface Namespace {
  name: string;
}

export interface LakeObject {
  name: string;
  kind: Kind;
}

export interface Column {
  name: string;
  type: string;
  nullable: boolean;
  doc?: string;
}

export interface Preview {
  schema: { name: string; type: string }[];
  data: Record<string, unknown[]>;
  row_count: number;
}

export interface Selection {
  catalog: string;
  namespace: string;
  name: string;
  kind: Kind;
}

/** The tools the app calls: exactly the host allowlist of spec §5. */
export const TOOLS = {
  open: "open_lakehouse_explorer",
  namespaces: "list_catalog_namespaces",
  objects: "list_namespace_tables",
  describe: "describe_table",
  preview: "preview_table",
  picker: "open_lakehouse_picker",
  query: "query_sql_readonly",
  queryDataFusion: "query_sql_datafusion",
  lakeQuery: "open_lake_query",
} as const;

/** Rows the app asks preview_table for (the server caps at 200). */
export const PREVIEW_ROWS = 50;
/** Most rows the grid will render whatever a result claims. */
export const MAX_GRID_ROWS = 200;
/** Most columns carried into model context, and their longest name/type. */
export const MAX_CONTEXT_COLUMNS = 500;
export const MAX_CONTEXT_TEXT = 255;

const IDENT = /^[a-z][a-z0-9_]*$/;

/** The server's identifier rule: lower-case letters, digits, underscores, at most 255. */
export function validName(name: unknown): name is string {
  return typeof name === "string" && name.length <= 255 && IDENT.test(name);
}

/** True when every part of a selection is a valid identifier (spec M6). */
export function validSelection(s: Selection): boolean {
  return validName(s.catalog) && validName(s.namespace) && validName(s.name) && (s.kind === "table" || s.kind === "view");
}

export function identifier(s: Selection): string {
  return `${s.catalog}.${s.namespace}.${s.name}`;
}

/** The exact ui/message text of "Use in chat" (spec M11; owner decision 2026-10-18). */
export function useInChatText(s: Selection): string {
  return "Use table `" + identifier(s) + "`";
}

/** What a Lakehouse Picker click sends (CAT-241): the backticked identifier as text, plus a resource_link naming the item for hosts that render chips. */
export type PickTarget =
  | { kind: "catalog"; catalog: string }
  | { kind: "namespace"; catalog: string; namespace: string }
  | { kind: Kind; catalog: string; namespace: string; name: string };

function pickSegments(t: PickTarget): string[] {
  return t.kind === "catalog" ? [t.catalog] : t.kind === "namespace" ? [t.catalog, t.namespace] : [t.catalog, t.namespace, t.name];
}

export function pickText(t: PickTarget): string {
  return "`" + pickSegments(t).join(".") + "`";
}

/** The `_meta` key Kobe reads to pick a chip icon for an inserted item. */
export const ITEM_KIND_META = "io.kobe/item-kind";
/** Scheme and authority of the resource_link URI that names a lake item. */
export const LAKEHOUSE_URI_PREFIX = "catalyst://lakehouse/";
/** Longest name and uri a pick link may carry (Kobe accepts under 512 and 2048). */
export const MAX_LINK_NAME = 511;
export const MAX_LINK_URI = 2047;

export type ItemKind = "catalog" | "namespace" | Kind;

/** The resource_link block a picker click sends after its text block. */
export interface PickLink {
  type: "resource_link";
  uri: string;
  name: string;
  title: string;
  _meta: { [ITEM_KIND_META]: ItemKind };
}

/** One text block as the SDK accepts it. */
export interface TextBlock {
  type: "text";
  text: string;
}

/**
 * The resource_link describing a picked item: `catalyst://lakehouse/<catalog>[/<namespace>[/<name>]]`
 * with every segment percent-encoded, the dotted name without backticks, the
 * last segment as the title, and the item's kind in `_meta`. Null when the
 * name or uri would exceed the caps, so the click still inserts text alone.
 */
export function pickLink(t: PickTarget): PickLink | null {
  const segments = pickSegments(t);
  const name = segments.join(".");
  const uri = LAKEHOUSE_URI_PREFIX + segments.map(encodeURIComponent).join("/");
  const title = t.kind === "catalog" ? t.catalog : t.kind === "namespace" ? t.namespace : t.name;
  if (name.length > MAX_LINK_NAME || uri.length > MAX_LINK_URI) return null;
  return { type: "resource_link", uri, name, title, _meta: { [ITEM_KIND_META]: t.kind } };
}

/** The whole ui/message content of one click: the text block, then at most one link. */
export function pickContent(t: PickTarget): (TextBlock | PickLink)[] {
  const text: TextBlock = { type: "text", text: pickText(t) };
  const link = pickLink(t);
  return link ? [text, link] : [text];
}

/** One ui/update-model-context message: structured data plus its text rendering. */
export interface ModelContext {
  structuredContent: Record<string, unknown>;
  text: string;
}

/** The Explorer's selection context (spec M11). */
export interface SelectionContext extends ModelContext {
  structuredContent: {
    catalog: string;
    namespace: string;
    name: string;
    kind: Kind;
    identifier: string;
    columns: { name: string; type: string; nullable: boolean }[];
  };
}

/** What ui/update-model-context carries for a selection (spec M11). */
export function modelContextFor(s: Selection, columns: Column[]): SelectionContext {
  const id = identifier(s);
  return {
    structuredContent: {
      catalog: s.catalog,
      namespace: s.namespace,
      name: s.name,
      kind: s.kind,
      identifier: id,
      columns: columns
        .filter((c) => c.name.length <= MAX_CONTEXT_TEXT && c.type.length <= MAX_CONTEXT_TEXT)
        .slice(0, MAX_CONTEXT_COLUMNS)
        .map((c) => ({ name: c.name, type: c.type, nullable: c.nullable })),
    },
    text: `The user selected the ${s.kind} ${id} (${columns.length} columns) in the Lakehouse Explorer.`,
  };
}

/**
 * Catalogs from open_lakehouse_explorer's structuredContent, or [] when the
 * result is not shaped as expected (untrusted host data: never throw).
 */
export function catalogsOf(structured: unknown): Catalog[] {
  const list = (structured as { catalogs?: unknown } | null | undefined)?.catalogs;
  if (!Array.isArray(list)) return [];
  return list.filter((c): c is Catalog => isObject(c) && validName(c.name) && typeof c.namespace_count === "number");
}

function isObject(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null;
}

// Tool results arrive through the host; the guards below keep a malformed or
// hostile result from throwing or from smuggling names past the identifier rule.

export function namespacesOf(v: unknown): Namespace[] {
  const list = isObject(v) ? v.namespaces : undefined;
  return Array.isArray(list) ? list.filter((n): n is Namespace => isObject(n) && validName(n.name)) : [];
}

export function objectsOf(v: unknown): { quality?: string; objects: LakeObject[] } {
  const list = isObject(v) ? v.objects : undefined;
  const objects = Array.isArray(list)
    ? list.filter((o): o is LakeObject => isObject(o) && validName(o.name) && (o.kind === "table" || o.kind === "view"))
    : [];
  const quality = isObject(v) && typeof v.quality === "string" && v.quality.length <= 32 ? v.quality : undefined;
  return { quality, objects };
}

export function columnsOf(v: unknown): Column[] {
  const list = isObject(v) ? v.columns : undefined;
  if (!Array.isArray(list)) return [];
  return list
    .filter((c): c is Record<string, unknown> => isObject(c) && typeof c.name === "string" && typeof c.type === "string")
    .map((c) => ({ name: String(c.name), type: String(c.type), nullable: c.nullable === true, ...(typeof c.doc === "string" ? { doc: c.doc } : {}) }));
}

export function previewOf(v: unknown): Preview {
  const schema = isObject(v) && Array.isArray(v.schema)
    ? v.schema.filter((c): c is { name: string; type: string } => isObject(c) && typeof c.name === "string").map((c) => ({ name: c.name, type: String(c.type ?? "") }))
    : [];
  const data = isObject(v) && isObject(v.data) ? (v.data as Record<string, unknown>) : {};
  const cols: Record<string, unknown[]> = Object.fromEntries(schema.map((c) => [c.name, Array.isArray(data[c.name]) ? (data[c.name] as unknown[]) : []]));
  const longest = Math.max(0, ...Object.values(cols).map((a) => a.length));
  const claimed = isObject(v) && typeof v.row_count === "number" && Number.isFinite(v.row_count) ? Math.max(0, Math.floor(v.row_count)) : 0;
  return { schema, data: cols, row_count: Math.min(claimed, longest, MAX_GRID_ROWS) };
}

/** True when a name matches the filter text (case-insensitive substring). */
export function matches(name: string, filter: string): boolean {
  const f = filter.trim().toLowerCase();
  return f === "" || name.toLowerCase().includes(f);
}

/** Display text of one preview cell. */
export function cellText(v: unknown): string {
  if (v === null || v === undefined) return "∅";
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

/** Error text of a failed tool result (the server's Python-shaped JSON or plain text). */
export function errorText(text: string | undefined): string {
  if (!text) return "The request failed.";
  try {
    const parsed = JSON.parse(text) as { detail?: unknown; status_code?: number };
    if (parsed.detail !== undefined) {
      const d = typeof parsed.detail === "string" ? parsed.detail : JSON.stringify(parsed.detail);
      return parsed.status_code ? `${d} (HTTP ${parsed.status_code})` : d;
    }
  } catch {
    /* not JSON: show as is */
  }
  return text;
}
