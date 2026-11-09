import type { DisplayMode, MessageContent, ToolOutcome } from "../src/bridge";
import type { FoundryBridge } from "../src/foundry/bridge";
import type { ModelContext } from "../src/model";
import type { PickerBridge } from "../src/picker/pickerBridge";

export interface Call {
  name: string;
  args: Record<string, unknown>;
}

type Responder = (args: Record<string, unknown>) => ToolOutcome<unknown> | Promise<ToolOutcome<unknown>>;

/** A Bridge that records every host interaction and answers tools from a table. */
export function fakeBridge(responders: Record<string, Responder>, opts: { fullscreen?: boolean; openLinks?: boolean } = {}) {
  const calls: Call[] = [];
  const contexts: ModelContext[] = [];
  /** Text of every ui/message (the first text block), in order. */
  const messages: string[] = [];
  /** Full content of every ui/message, in order. */
  const sent: MessageContent[] = [];
  const modes: DisplayMode[] = [];
  /** Every URL the app asked the host to open, in order. */
  const opened: string[] = [];
  /** Every drag notification as [method suffix, params], in order. */
  const drags: [string, Record<string, unknown>][] = [];
  // Both app-specific bridges are supersets of Bridge, so every app's tests can use this one fake.
  const bridge: FoundryBridge & PickerBridge = {
    async callTool<T>(name: string, args: Record<string, unknown>) {
      calls.push({ name, args });
      const r = responders[name];
      if (!r) return { ok: false, error: `no responder for ${name}` };
      return (await r(args)) as ToolOutcome<T>;
    },
    async updateModelContext(c) {
      contexts.push(c);
    },
    async sendMessage(content) {
      const blocks: MessageContent = typeof content === "string" ? [{ type: "text", text: content }] : content;
      sent.push(blocks);
      messages.push(blocks.find((b): b is { type: "text"; text: string } => b.type === "text")?.text ?? "");
    },
    canFullscreen: () => opts.fullscreen ?? false,
    async requestDisplayMode(mode) {
      modes.push(mode);
      return mode;
    },
    canOpenLinks: () => opts.openLinks ?? true,
    async openLink(url) {
      opened.push(url);
    },
    dragStart: (item, x, y) => void drags.push(["start", { item, x, y }]),
    dragMove: (x, y) => void drags.push(["move", { x, y }]),
    dragEnd: (x, y) => void drags.push(["end", { x, y }]),
    dragCancel: () => void drags.push(["cancel", {}]),
  };
  return { bridge, calls, contexts, messages, sent, modes, opened, drags };
}

export const ok = <T,>(value: T): ToolOutcome<T> => ({ ok: true, value });
export const fail = (error: string): ToolOutcome<never> => ({ ok: false, error });
