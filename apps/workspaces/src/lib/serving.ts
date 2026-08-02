/**
 * Model Serving display layer — the serving twin of `lib/workload.ts`.
 *
 * Everything the UI derives from serving DTOs lives here: deployment status
 * styling, client-side endpoint construction, signature-driven example
 * records, and the generated sample-code snippets. Components import these
 * instead of re-deriving them.
 */

import type {
  Deployment, DeploymentStatus, ModelSignature, ServingVersion,
} from "./api";
import type { StatusDotStatus } from "@catalyst/ui";

// ── deployment status styling (mirrors WORKLOAD_STATE_STYLE) ────────────────

export interface DeploymentStatusStyle {
  label: string;
  tone: StatusDotStatus;
  /** Tile left rail — semantic token classes only, no bespoke hex. */
  rail: string;
  pulse: boolean;
}

export const DEPLOYMENT_STATUS_STYLE: Record<DeploymentStatus, DeploymentStatusStyle> = {
  deploying: { label: "Deploying", tone: "warning", rail: "bg-status-warning", pulse: true },
  promoting: { label: "Promoting", tone: "warning", rail: "bg-status-warning", pulse: true },
  healthy: { label: "Healthy", tone: "success", rail: "bg-status-success", pulse: false },
  failed: { label: "Failed", tone: "error", rail: "bg-status-error", pulse: false },
  idle: { label: "Idle", tone: "neutral", rail: "bg-muted-foreground", pulse: false },
  stopped: { label: "Stopped", tone: "neutral", rail: "bg-muted-foreground", pulse: false },
};

/** Statuses that warrant fast polling — the deployment is mid-transition. */
export const isTransitioning = (d?: Deployment | null): boolean =>
  d != null && (d.status === "deploying" || d.status === "promoting");

// ── endpoints (client-side constructed; the portal runs on foundry.<domain>,
//    the serve host is serve.foundry.<domain>) ───────────────────────────────

export function servingExternalBase(ws: string, proj: string, slug: string): string {
  const host = typeof window !== "undefined" ? window.location.host : "foundry.example";
  return `https://serve.${host}/${ws}/${proj}/${slug}`;
}

export const servingClusterBase = (ws: string, proj: string, slug: string): string =>
  `http://catalyst-serving.catalyst.svc.cluster.local/${ws}/${proj}/${slug}`;

// ── artifacts ───────────────────────────────────────────────────────────────

/** Bare booster files carry no embedded schema — a signature is REQUIRED. */
export const BARE_BOOSTER_EXTENSIONS = [".ubj", ".json", ".bst"] as const;

export const isBareBooster = (filename: string): boolean =>
  BARE_BOOSTER_EXTENSIONS.some((ext) => filename.toLowerCase().endsWith(ext));

export const SIGNATURE_PLACEHOLDER =
  '{"inputs": [{"name": "age", "type": "double"}], "outputs": [{"type": "double"}]}';

export function formatBytes(n?: number | null): string {
  if (n == null || !Number.isFinite(n)) return "—";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KiB`;
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MiB`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GiB`;
}

// ── signature-driven forms & examples ───────────────────────────────────────

const NUMERIC_TYPES = new Set([
  "double", "float", "long", "integer", "int", "short", "byte", "decimal",
]);

export const isNumericType = (t: string): boolean => NUMERIC_TYPES.has(t.toLowerCase());
export const isBooleanType = (t: string): boolean => t.toLowerCase() === "boolean";

export function exampleValue(type: string): unknown {
  if (isNumericType(type)) return 0;
  if (isBooleanType(type)) return false;
  return "value";
}

/** One example record derived from the signature (Raw JSON prefill, snippets). */
export function exampleRecord(sig: ModelSignature | null | undefined): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [i, f] of (sig?.inputs ?? []).entries()) {
    out[f.name ?? `f${i}`] = exampleValue(f.type);
  }
  return out;
}

/** The version whose signature drives the console/snippets: the deployment's
 * active version when known, else the newest valid one. */
export function activeSignatureVersion(
  versions: ServingVersion[], deployment: Deployment | null,
): ServingVersion | null {
  if (deployment?.active_version != null) {
    const hit = versions.find((v) => v.version === deployment.active_version);
    if (hit) return hit;
  }
  if (deployment?.active_version_id) {
    const hit = versions.find((v) => v.id === deployment.active_version_id);
    if (hit) return hit;
  }
  const valid = versions.filter((v) => v.validation_status === "valid");
  return valid.sort((a, b) => b.version - a.version)[0] ?? null;
}

// ── generated sample code (`<API_KEY>` placeholder, never a real key) ───────

const recordJson = (record: Record<string, unknown>): string => JSON.stringify([record]);

export function curlSnippet(base: string, record: Record<string, unknown>, apiKey = "<API_KEY>", inCluster = false): string {
  if (inCluster) apiKey = "$CATALYST_SERVING_TOKEN"; // injected into every Runtime (phase 3)
  return `curl -s -X POST "${base}/infer" \\
  -H "X-API-Key: ${apiKey}" \\
  -H "Content-Type: application/json" \\
  -d '${recordJson(record)}'
# add ?proba=true for class probabilities · ${base}/health · ${base}/docs`;
}

export function pythonSnippet(base: string, record: Record<string, unknown>, inCluster = false): string {
  const keyExpr = inCluster
    ? 'os.environ["CATALYST_SERVING_TOKEN"]  # injected into every Runtime'
    : '"<API_KEY>"';
  const importLine = inCluster ? "import os\nimport requests" : "import requests";
  return `${importLine}

BASE = "${base}"
records = ${recordJson(record)}

resp = requests.post(
    f"{BASE}/infer",  # add params={"proba": "true"} for class probabilities
    headers={"X-API-Key": ${keyExpr}},
    json=records,
    timeout=30,
)
resp.raise_for_status()
body = resp.json()
print(body["predictions"], "· model_version", body["model_version"])`;
}

export function jsSnippet(base: string, record: Record<string, unknown>, inCluster = false): string {
  const keyExpr = inCluster
    ? "process.env.CATALYST_SERVING_TOKEN!  // injected into every Runtime"
    : '"<API_KEY>"';
  return `const BASE = "${base}";
const records = ${recordJson(record)};

const resp = await fetch(\`\${BASE}/infer\`, {  // append ?proba=true for probabilities
  method: "POST",
  headers: { "X-API-Key": ${keyExpr}, "Content-Type": "application/json" },
  body: JSON.stringify(records),
});
if (!resp.ok) throw new Error(\`inference failed (\${resp.status})\`);
const { predictions, model_version, request_id } = await resp.json();
console.log(predictions, model_version, request_id);`;
}

// ── misc display ────────────────────────────────────────────────────────────

export const VALIDATION_BADGE: Record<string, { label: string; tone: StatusDotStatus }> = {
  pending: { label: "Pending", tone: "neutral" },
  validating: { label: "Validating", tone: "warning" },
  valid: { label: "Valid", tone: "success" },
  rejected: { label: "Rejected", tone: "error" },
};

/** Live slugifier for the configure step: lowercase [a-z][a-z0-9-]{0,62}. */
export function slugifyModelName(name: string): string {
  return name
    .toLowerCase()
    .replace(/[^a-z0-9-]+/g, "-")
    .replace(/^[^a-z]+/, "")
    .replace(/-+/g, "-")
    .replace(/-+$/, "")
    .slice(0, 63);
}

export const MODEL_SLUG_RE = /^[a-z][a-z0-9-]{0,62}$/;

export const RESOURCE_PROFILES: { id: "small" | "medium" | "large"; label: string; detail: string }[] = [
  { id: "small", label: "Small", detail: "0.5 CPU · 1 GiB" },
  { id: "medium", label: "Medium", detail: "1 CPU · 2 GiB" },
  { id: "large", label: "Large", detail: "2 CPU · 4 GiB" },
];
