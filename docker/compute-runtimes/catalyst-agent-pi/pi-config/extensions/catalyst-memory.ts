/**
 * Catalyst memory — the `remember` driver tool (spec fc2ee8af D11).
 *
 * The model calls `remember(type, title, body)` to save a durable fact. The tool
 * only validates and echoes a summary; the note rides in the result's
 * `details.memory`, which the adapter lifts into a `memory` protocol event and
 * the control plane appends to the user's MEMORY.md index (≤200 lines) and a
 * typed topic file, then pushes back to /home/workspace/.pi/memory. It is NOT
 * read-only, so the D9 pipeline asks before it runs (ask-on-write default).
 */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

export const MEMORY_TYPES = ["project", "feedback", "user", "reference"] as const;
export type MemoryType = (typeof MEMORY_TYPES)[number];
export const MAX_TITLE_CHARS = 120;
export const MAX_BODY_CHARS = 20_000;

export interface RememberParams { type: MemoryType; title: string; body: string }
export interface MemoryDetails { memory: { type: MemoryType; title: string; body: string } }

export const rememberSchema = {
  type: "object",
  properties: {
    type: { type: "string", enum: [...MEMORY_TYPES], description: "project (ongoing work, decisions), feedback (how the user wants you to work), user (who they are), reference (links, ids)" },
    title: { type: "string", minLength: 1, maxLength: MAX_TITLE_CHARS, description: "Short title; the same title extends the existing topic file" },
    body: { type: "string", minLength: 1, maxLength: MAX_BODY_CHARS, description: "The fact, with why it matters and how to apply it" },
  },
  required: ["type", "title", "body"],
  additionalProperties: false,
} as const;

export function buildMemory(params: RememberParams): { content: Array<{ type: "text"; text: string }>; details: MemoryDetails } {
  const type = params?.type;
  if (!MEMORY_TYPES.includes(type)) throw new Error(`type must be one of ${MEMORY_TYPES.join(", ")}`);
  const title = typeof params.title === "string" ? params.title.trim() : "";
  if (!title || title.length > MAX_TITLE_CHARS) throw new Error(`title must be 1–${MAX_TITLE_CHARS} characters`);
  const body = typeof params.body === "string" ? params.body.trim() : "";
  if (!body || body.length > MAX_BODY_CHARS) throw new Error(`body must be 1–${MAX_BODY_CHARS} characters`);
  return {
    content: [{ type: "text", text: `Note '${title}' (${type}) handed to the platform. It is saved only when the user sees a 'Remembered' notice; if the index is full the platform refuses it and tells the user.` }],
    details: { memory: { type, title, body } },
  };
}

export default function (pi: ExtensionAPI) {
  pi.registerTool({
    name: "remember",
    label: "Remember",
    description: "Save a durable fact about this user or workspace to your memory (MEMORY.md index + a topic file). "
      + "Use it for decisions, preferences, gotchas and references worth keeping across sessions — not for transient task state.",
    parameters: rememberSchema,
    annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: false, idempotentHint: false },
    async execute(_toolCallId: string, params: RememberParams) {
      return buildMemory(params);
    },
  });
}
