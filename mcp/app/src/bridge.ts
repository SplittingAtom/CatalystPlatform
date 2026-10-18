import type { App } from "@modelcontextprotocol/ext-apps";
import { errorText, type ModelContext } from "./model";

export type DisplayMode = "inline" | "fullscreen";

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
  sendMessage(text: string): Promise<void>;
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
    async sendMessage(text) {
      await app.sendMessage({ role: "user", content: [{ type: "text", text }] });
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
