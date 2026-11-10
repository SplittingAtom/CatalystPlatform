// Pure model of Foundry Containers (CAT-248): the guard for open_containers'
// untrusted structuredContent (list_containers' shape), the filter, and the
// two messages the app sends the host. No DOM, no bridge: unit-testable.
import type { ModelContext } from "../../model";

export const CONTAINERS_TOOL = "open_containers";

export const CONTAINER_TYPES = ["development", "application", "agent", "model"] as const;
export type ContainerType = (typeof CONTAINER_TYPES)[number];

const MAX_NAME = 200;
const MAX_DESCRIPTION = 1000;
const MAX_PORT = 65535;
// Same rules as ../model.ts and foundry-mcp's own validation.
const WORKSPACE_REF = /^[a-z0-9][a-z0-9._-]{0,99}$/;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const SLUG = /^[a-z0-9][a-z0-9-]{1,62}$/;
const STATUS = /^[a-z_]{1,32}$/;

export interface Container {
  id: string;
  name: string;
  slug?: string;
  description?: string;
  status?: string;
  appPort?: number;
  supportedTypes: ContainerType[];
  supportsPause?: boolean;
}

export interface Listing {
  /** "" when the app was opened without a workspace. */
  workspaceRef: string;
  containers: Container[];
  truncated: boolean;
}

function isObject(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function typesOf(v: unknown): ContainerType[] {
  if (!Array.isArray(v)) return [];
  return CONTAINER_TYPES.filter((t) => v.includes(t));
}

// eslint-disable-next-line no-control-regex -- control characters are exactly what is stripped
const CONTROL = /[\u0000-\u001f\u007f]/g;

/** A one-line text field: control characters stripped, trimmed, bounded; undefined when unusable. */
function lineOf(v: unknown, max: number): string | undefined {
  if (typeof v !== "string") return undefined;
  const s = v.replace(CONTROL, "").trim();
  return s !== "" && s.length <= max ? s : undefined;
}

/** One list_containers row, or null when its id or name is unusable. */
function containerOf(r: Record<string, unknown>): Container | null {
  if (typeof r.id !== "string" || !UUID.test(r.id)) return null;
  const name = lineOf(r.name, MAX_NAME);
  if (name === undefined) return null;
  const description = lineOf(r.description, MAX_DESCRIPTION);
  const port = r.app_port;
  return {
    id: r.id,
    name,
    ...(typeof r.slug === "string" && SLUG.test(r.slug) ? { slug: r.slug } : {}),
    ...(description !== undefined ? { description } : {}),
    ...(typeof r.status === "string" && STATUS.test(r.status) ? { status: r.status } : {}),
    ...(Number.isInteger(port) && (port as number) >= 1 && (port as number) <= MAX_PORT ? { appPort: port as number } : {}),
    supportedTypes: typesOf(r.supported_types),
    ...(typeof r.supports_pause === "boolean" ? { supportsPause: r.supports_pause } : {}),
  };
}

/** open_containers' result as the table consumes it; never throws on hostile input. */
export function containersOf(structured: unknown): Listing {
  const s = isObject(structured) ? structured : {};
  const rows = Array.isArray(s.containers) ? s.containers.filter(isObject) : [];
  return {
    workspaceRef: typeof s.workspace_ref === "string" && WORKSPACE_REF.test(s.workspace_ref) ? s.workspace_ref : "",
    containers: rows.map(containerOf).filter((c): c is Container => c !== null),
    truncated: s.truncated === true,
  };
}

/** Case-insensitive match on name, slug, description or a supported type. */
export function filterContainers(list: Container[], query: string): Container[] {
  const q = query.trim().toLowerCase();
  if (q === "") return list;
  return list.filter((c) =>
    [c.name, c.slug ?? "", c.description ?? "", ...c.supportedTypes].some((field) => field.toLowerCase().includes(q)),
  );
}

/** "7 containers, 6 ready" (+ "(list truncated)"). */
export function countText(listing: Listing): string {
  const n = listing.containers.length;
  const ready = listing.containers.filter((c) => c.status === "ready").length;
  return `${n} ${n === 1 ? "container" : "containers"}, ${ready} ready${listing.truncated ? " (list truncated)" : ""}`;
}

/** The badge class of a status: ready, building and failed get their own. */
export function statusClass(status: string | undefined): string {
  return status === "ready" || status === "building" || status === "failed" ? `status-${status}` : "status-other";
}

/** The exact ui/message text of "Use in chat". Backticks in a name would break the code span. */
export function useInChatText(c: Container): string {
  return `Use Container \`${c.slug ?? c.name.replace(/`/g, "'")}\` (id \`${c.id}\`)`;
}

export interface ContainerContext extends ModelContext {
  structuredContent: {
    container: {
      id: string;
      name: string;
      slug?: string;
      description?: string;
      status?: string;
      app_port?: number;
      supported_types: ContainerType[];
      supports_pause?: boolean;
    };
  };
}

/** What ui/update-model-context carries when a row is selected (CAT-248). */
export function containerContext(c: Container): ContainerContext {
  const ident = c.slug ? `${c.slug}, id ${c.id}` : `id ${c.id}`;
  const facts = [
    `status ${c.status ?? "unknown"}`,
    `types ${c.supportedTypes.length > 0 ? c.supportedTypes.join(", ") : "none"}`,
    ...(c.appPort !== undefined ? [`port ${c.appPort}`] : []),
  ];
  return {
    structuredContent: {
      container: {
        id: c.id,
        name: c.name,
        ...(c.slug !== undefined ? { slug: c.slug } : {}),
        ...(c.description !== undefined ? { description: c.description } : {}),
        ...(c.status !== undefined ? { status: c.status } : {}),
        ...(c.appPort !== undefined ? { app_port: c.appPort } : {}),
        supported_types: [...c.supportedTypes],
        ...(c.supportsPause !== undefined ? { supports_pause: c.supportsPause } : {}),
      },
    },
    text: `Selected Container ${c.name} (${ident}): ${facts.join(", ")}.`,
  };
}
