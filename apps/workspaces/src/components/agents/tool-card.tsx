"use client";

import { Wrench } from "lucide-react";
import type { ToolCallMessagePartProps } from "@assistant-ui/react";

const short = (value: unknown, max = 600): string => {
  const text = typeof value === "string" ? value : (JSON.stringify(value ?? null) ?? "");
  return text.length > max ? `${text.slice(0, max)}…` : text;
};

/** Heuristic risk label for tool calls that ran without an approval (D9: those
 * were allowed by mode/rules/annotations, so they are read-only or allow-listed). */
export function toolRisk(toolName: string): { label: string; cls: string } {
  if (/^mcp__.*__(list_|describe_|get_|search_|query_event_log|query_sql_readonly|read_group|poll_events)/.test(toolName) || /^(read|grep|glob|ls|find)$/.test(toolName)) {
    return { label: "read-only", cls: "text-status-success" };
  }
  if (/query_sql$/.test(toolName)) return { label: "lake SQL", cls: "text-status-warning" };
  if (/^(bash|write|edit|multiedit)$/.test(toolName)) return { label: "write", cls: "text-status-warning" };
  return { label: "tool", cls: "text-muted-foreground" };
}

/** Fallback renderer for any tool call: name, risk badge, args summary, result. */
export function ToolCard({ toolName, argsText, result, isError, status }: ToolCallMessagePartProps) {
  const risk = toolRisk(toolName);
  const running = status.type === "running" || (result === undefined && status.type !== "incomplete");
  return (
    <details className="my-1 rounded-md border bg-muted/40 px-3 py-1.5 text-xs" data-role="tool" data-tool={toolName}>
      <summary className="flex cursor-pointer items-center gap-2">
        <Wrench className="h-3.5 w-3.5 text-muted-foreground" />
        <code className="font-medium">{toolName}</code>
        <span className={`rounded px-1 text-[10px] uppercase tracking-wider ${risk.cls}`}>{risk.label}</span>
        <span className="ml-auto text-muted-foreground">{running ? "running…" : isError ? "failed" : "done"}</span>
      </summary>
      <pre className="mt-1 overflow-x-auto whitespace-pre-wrap">{short(argsText)}</pre>
      {!running && result !== undefined && (
        <pre className={`mt-1 overflow-x-auto whitespace-pre-wrap ${isError ? "text-status-error" : ""}`}>{short(result)}</pre>
      )}
    </details>
  );
}
