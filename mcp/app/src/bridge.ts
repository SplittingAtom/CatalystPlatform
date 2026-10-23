import type { App, McpUiMessageRequest } from "@modelcontextprotocol/ext-apps";
import { errorText, type ModelContext } from "./model";

export type DisplayMode = "inline" | "fullscreen";

/** The content blocks of one ui/message, as the SDK types them. */
export type MessageContent = McpUiMessageRequest["params"]["content"];

/** Result of one tools/call as the app consumes it. */
export type ToolOutcome<T> = { ok: true; value: T } | { ok: false; error: string };

/**
 * Everything the app asks of its host. The production implementation wraps
 * the ext-apps App; tests use a fake. Deliberately no link-opening or
 * file-download methods: the Explorer never uses them (spec M11).
 */
export interface Bridge {
  callTool<T>(name: string, args: Record<string, unknown>): Promise<ToolOutcome<T>>;
  updateModelContext(context: ModelContext): Promise<void>;
  /** Sends one role-user ui/message: a string becomes a single text block; an array is sent as given. */
  sendMessage(content: string | MessageContent): Promise<void>;
  canFullscreen(): boolean;
  requestDisplayMode(mode: DisplayMode): Promise<DisplayMode>;
}

interface RawResult {
  isError?: boolean;
  structuredContent?: unknown;
  content?: { type: string; text?: string }[];
}

function firstText(r: RawResult): string | undefined {
  return r.content?.find((c) => c.type === "text")?.text;
}

export function appBridge(app: App): Bridge {
  return {
    async callTool<T>(name: string, args: Record<string, unknown>): Promise<ToolOutcome<T>> {
      try {
        const r = (await app.callServerTool({ name, arguments: args })) as RawResult;
        if (r.isError) return { ok: false, error: errorText(firstText(r)) };
        return { ok: true, value: r.structuredContent as T };
      } catch (err) {
        return { ok: false, error: err instanceof Error ? err.message : String(err) };
      }
    },
    async updateModelContext(context) {
      await app.updateModelContext({
        structuredContent: context.structuredContent,
        content: [{ type: "text", text: context.text }],
      });
    },
    async sendMessage(content) {
      const blocks: MessageContent = typeof content === "string" ? [{ type: "text", text: content }] : content;
      await app.sendMessage({ role: "user", content: blocks });
    },
    canFullscreen() {
      return app.getHostContext()?.availableDisplayModes?.includes("fullscreen") ?? false;
    },
    async requestDisplayMode(mode) {
      const r = await app.requestDisplayMode({ mode });
      return (r.mode as DisplayMode) ?? "inline";
    },
  };
}
