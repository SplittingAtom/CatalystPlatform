// Pure model of Catalyst Storage (CAT-248): guards for open_storage's
// untrusted structuredContent and the two model contexts the app publishes.
// No DOM, no bridge: unit-testable, and nothing here throws on hostile input.
import type { ModelContext } from "../model";

export const STORAGE_TOOL = "open_storage";

/** Tiers shown first, in this order; any other tier key follows, sorted. */
export const TIER_ORDER = ["bronze", "silver", "gold", "sandbox"] as const;

const MAX_TEXT = 255;
const MAX_DESCRIPTION = 1000;
const MAX_BUCKETS = 500;
const MAX_TIERS = 32;

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const TOKEN = /^[a-z_]{1,32}$/;
// One-line fields reach model-context text: no control characters (CAT-248).
const CONTROL = /[\u0000-\u001f\u007f]/;

export interface Bucket {
  id: string;
  name: string;
  bucket_name: string;
  /** Runtime data, shown as plain text and never followed. */
  endpoint: string;
  region?: string;
  tiers: string[];
  priority: number;
  warehouse_prefix?: string;
  status?: string;
  is_default: boolean;
  category?: string;
  has_custom_credentials: boolean;
  description?: string;
}

export interface StorageView {
  bucket_count: number;
  default_bucket?: string;
  tier_coverage: Record<string, boolean>;
  buckets: Bucket[];
  count: number;
  include_disabled: boolean;
}

function isObject(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function text(v: unknown, max = MAX_TEXT): string | undefined {
  return typeof v === "string" && v !== "" && v.length <= max && !CONTROL.test(v) ? v : undefined;
}

function token(v: unknown): string | undefined {
  return typeof v === "string" && TOKEN.test(v) ? v : undefined;
}

function count(v: unknown): number | undefined {
  return typeof v === "number" && Number.isSafeInteger(v) && v >= 0 ? v : undefined;
}

function tiersOf(v: unknown): string[] {
  if (!Array.isArray(v)) return [];
  return [...new Set(v.filter((t): t is string => token(t) !== undefined))].slice(0, MAX_TIERS);
}

/** One bucket, or null when a required field is missing or malformed. */
function bucketOf(b: Record<string, unknown>): Bucket | null {
  const id = typeof b.id === "string" && UUID.test(b.id) ? b.id : undefined;
  const name = text(b.name);
  const bucketName = text(b.bucket_name);
  const endpoint = text(b.endpoint);
  const priority = typeof b.priority === "number" && Number.isSafeInteger(b.priority) ? b.priority : undefined;
  if (!id || !name || !bucketName || !endpoint || priority === undefined) return null;
  const region = text(b.region);
  const prefix = text(b.warehouse_prefix);
  const status = token(b.status);
  const category = token(b.category);
  const description = typeof b.description === "string" && b.description !== "" && b.description.length <= MAX_DESCRIPTION ? b.description : undefined;
  return {
    id, name, bucket_name: bucketName, endpoint,
    ...(region ? { region } : {}),
    tiers: tiersOf(b.tiers),
    priority,
    ...(prefix ? { warehouse_prefix: prefix } : {}),
    ...(status ? { status } : {}),
    is_default: b.is_default === true,
    ...(category ? { category } : {}),
    has_custom_credentials: b.has_custom_credentials === true,
    ...(description ? { description } : {}),
  };
}

function coverageOf(v: unknown): Record<string, boolean> {
  if (!isObject(v)) return {};
  // fromEntries defines own properties, so a "__proto__" key stays a plain key.
  return Object.fromEntries(
    Object.entries(v)
      .filter(([k]) => TOKEN.test(k))
      .slice(0, MAX_TIERS)
      .map(([k, covered]) => [k, covered === true]),
  );
}

/** open_storage's structuredContent as the app renders it (CAT-248); never throws. */
export function storageOf(structured: unknown): StorageView {
  const s = isObject(structured) ? structured : {};
  const raw = Array.isArray(s.buckets) ? s.buckets.filter(isObject) : [];
  const seen = new Set<string>();
  const buckets = raw
    .map(bucketOf)
    .filter((b): b is Bucket => b !== null && !seen.has(b.id) && Boolean(seen.add(b.id)))
    .slice(0, MAX_BUCKETS);
  const defaultBucket = text(s.default_bucket);
  return {
    bucket_count: count(s.bucket_count) ?? buckets.filter((b) => b.status !== "disabled").length,
    ...(defaultBucket ? { default_bucket: defaultBucket } : {}),
    tier_coverage: coverageOf(s.tier_coverage),
    buckets,
    count: count(s.count) ?? buckets.length,
    include_disabled: s.include_disabled === true,
  };
}

/** The view of a launch tool result, or null when there is no structuredContent at all. */
export function openedStorageOf(structured: unknown): StorageView | null {
  return isObject(structured) ? storageOf(structured) : null;
}

/** Tier keys in display order: bronze, silver, gold, sandbox, then the rest sorted. */
export function tierOrder(coverage: Record<string, boolean>): string[] {
  const keys = Object.keys(coverage);
  const known: string[] = TIER_ORDER.filter((t) => keys.includes(t));
  const others = keys.filter((k) => !known.includes(k)).sort();
  return [...known, ...others];
}

function list(items: string[]): string {
  return items.length > 0 ? items.join(", ") : "none";
}

/** One-line overview for model context. */
export function overviewText(view: StorageView): string {
  const tiers = tierOrder(view.tier_coverage);
  const covered = tiers.filter((t) => view.tier_coverage[t]);
  const missing = tiers.filter((t) => !view.tier_coverage[t]);
  const n = view.bucket_count;
  const def = view.default_bucket ? `default ${view.default_bucket}` : "no default";
  const notCovered = missing.length > 0 ? `; not covered: ${list(missing)}` : "";
  return `Catalyst storage: ${n} ${n === 1 ? "bucket" : "buckets"} (${def}); tiers covered: ${list(covered)}${notCovered}.`;
}

/** One-line description of the selected bucket for model context. */
export function bucketText(b: Bucket): string {
  return (
    `Selected storage bucket ${b.name} (s3 ${b.bucket_name} at ${b.endpoint}): tiers ${list(b.tiers)}, ` +
    `category ${b.category ?? "unknown"}, status ${b.status ?? "unknown"}, priority ${b.priority}, default ${b.is_default ? "yes" : "no"}.`
  );
}

export interface BucketContext extends ModelContext {
  structuredContent: { bucket: Bucket };
}

/** What ui/update-model-context carries when a bucket is selected (CAT-248). */
export function bucketContext(b: Bucket): BucketContext {
  return { structuredContent: { bucket: { ...b, tiers: [...b.tiers] } }, text: bucketText(b) };
}

export interface OverviewContext extends ModelContext {
  structuredContent: {
    bucket_count: number;
    default_bucket?: string;
    tier_coverage: Record<string, boolean>;
    count: number;
    include_disabled: boolean;
    updated_at: string;
  };
}

/** What ui/update-model-context carries after every successful load (CAT-248). */
export function overviewContext(view: StorageView, updatedAt: Date): OverviewContext {
  return {
    structuredContent: {
      bucket_count: view.bucket_count,
      ...(view.default_bucket ? { default_bucket: view.default_bucket } : {}),
      tier_coverage: { ...view.tier_coverage },
      count: view.count,
      include_disabled: view.include_disabled,
      updated_at: updatedAt.toISOString(),
    },
    text: overviewText(view),
  };
}

/** "12:04:31", local time, for the bar's "updated" label. */
export function clockText(d: Date): string {
  return [d.getHours(), d.getMinutes(), d.getSeconds()].map((n) => String(n).padStart(2, "0")).join(":");
}

/** CSS modifier of a status badge. */
export function statusClass(status: string | undefined): "status-active" | "status-disabled" | "status-other" {
  return status === "active" ? "status-active" : status === "disabled" ? "status-disabled" : "status-other";
}
