/**
 * Catalyst artifacts — the `create_artifact` driver tool (spec fc2ee8af D10).
 *
 * The model calls `create_artifact(kind, title, content[, language])` to hand
 * the user a renderable thing (an HTML page or chart, an SVG, a code file, a
 * markdown document). The tool itself only validates and echoes a summary; the
 * body rides in the result's `details.artifact`, which the adapter lifts into a
 * dedicated `artifact` protocol event and the control plane persists to MinIO
 * (the record keeps a reference, never the body inline). Pure helpers are
 * exported for tests; the default export registers the tool with Pi.
 */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

export const ARTIFACT_KINDS = ["html", "svg", "code", "markdown"] as const;
export type ArtifactKind = (typeof ARTIFACT_KINDS)[number];
export const MAX_TITLE_CHARS = 200;
export const MAX_CONTENT_BYTES = 2_000_000;

export interface ArtifactParams {
  kind: ArtifactKind;
  title: string;
  content: string;
  language?: string;
}

export interface ArtifactDetails {
  artifact: { kind: ArtifactKind; title: string; content: string; bytes: number; language: string | undefined };
}

// Plain JSON Schema (Pi validates tool parameters with typebox, which accepts standard schemas);
// keeping it dependency-free lets the pure helpers run under node --test outside the image.
export const createArtifactSchema = {
  type: "object",
  properties: {
    kind: { type: "string", enum: [...ARTIFACT_KINDS], description: "html (a full page, rendered in a sandboxed frame), svg, code, or markdown" },
    title: { type: "string", minLength: 1, maxLength: MAX_TITLE_CHARS, description: "Short human title shown in the artifact panel" },
    content: { type: "string", minLength: 1, description: "The complete artifact body (self-contained; inline CSS/JS only, no external URLs)" },
    language: { type: "string", maxLength: 40, description: "For kind=code: the language (python, sql, typescript, …)" },
  },
  required: ["kind", "title", "content"],
  additionalProperties: false,
} as const;

export function buildArtifact(params: ArtifactParams): { content: Array<{ type: "text"; text: string }>; details: ArtifactDetails } {
  const kind = params?.kind;
  if (!ARTIFACT_KINDS.includes(kind)) throw new Error(`kind must be one of ${ARTIFACT_KINDS.join(", ")}`);
  const title = typeof params.title === "string" ? params.title.trim() : "";
  if (!title || title.length > MAX_TITLE_CHARS) throw new Error(`title must be 1–${MAX_TITLE_CHARS} characters`);
  const content = typeof params.content === "string" ? params.content : "";
  if (!content) throw new Error("content must be a non-empty string");
  const bytes = Buffer.byteLength(content, "utf8");
  if (bytes > MAX_CONTENT_BYTES) throw new Error(`content is ${bytes} bytes; the limit is ${MAX_CONTENT_BYTES} bytes`);
  const language = kind === "code" && typeof params.language === "string" && params.language.trim() ? params.language.trim().toLowerCase() : undefined;
  return {
    content: [{ type: "text", text: `Artifact '${title}' (${kind}${language ? `/${language}` : ""}, ${bytes} bytes) created and shown to the user in the artifact panel.` }],
    details: { artifact: { kind, title, content, bytes, language } },
  };
}

export default function (pi: ExtensionAPI) {
  pi.registerTool({
    name: "create_artifact",
    label: "Create artifact",
    description: "Create a renderable artifact for the user: an HTML page or chart, an SVG, a code file, or a markdown document. "
      + "Use it whenever the answer is best shown rather than told (charts, tables as HTML, generated code, reports). "
      + "The body must be self-contained (no external scripts, styles or images).",
    parameters: createArtifactSchema,
    annotations: { readOnlyHint: true, destructiveHint: false, openWorldHint: false, idempotentHint: true },
    async execute(_toolCallId: string, params: ArtifactParams) {
      return buildArtifact(params);
    },
  } as any);
}
