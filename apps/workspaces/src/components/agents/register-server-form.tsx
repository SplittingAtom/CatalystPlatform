"use client";

import { useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@catalyst/ui";
import type { McpAuthKind } from "@/lib/agents";

export interface RegisterServerDraft { name: string; url: string; auth_kind: McpAuthKind; scope: "workspace" | "personal" }
export interface RegisterServerFormProps {
  busy: boolean;
  canShare: boolean;
  onSubmit: (draft: RegisterServerDraft) => void;
  onCancel: () => void;
}

export function validateRegisterDraft(d: RegisterServerDraft): Record<string, string> {
  const errors: Record<string, string> = {};
  if (!/^[A-Za-z0-9_-]{1,64}$/.test(d.name)) errors.name = "letters, digits, _ and - only (max 64)";
  if (!/^https:\/\/[^\s/]+/.test(d.url)) errors.url = "must be an https:// URL";
  return errors;
}

const input = "w-full rounded-md border bg-card px-2 py-1.5 text-sm";

/** Register a remote Streamable HTTP MCP server once; each user connects individually (D7). */
export function RegisterServerForm({ busy, canShare, onSubmit, onCancel }: RegisterServerFormProps) {
  const [draft, setDraft] = useState<RegisterServerDraft>({ name: "", url: "", auth_kind: "oauth", scope: "personal" });
  const errors = validateRegisterDraft(draft);
  const set = <K extends keyof RegisterServerDraft>(k: K) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setDraft({ ...draft, [k]: e.target.value as RegisterServerDraft[K] });
  return (
    <form data-testid="register-form" onSubmit={(e) => { e.preventDefault(); if (Object.keys(errors).length === 0) onSubmit(draft); }}>
      <Card>
        <CardHeader>
          <CardTitle><h2 className="text-base font-semibold">Register an MCP server</h2></CardTitle>
        </CardHeader>
        <CardContent className="space-y-3">
          <div><label htmlFor="mcp-name" className="text-xs font-medium">Name</label><input id="mcp-name" className={input} value={draft.name} onChange={set("name")} spellCheck={false} />{draft.name && errors.name && <p className="text-xs text-status-error">{errors.name}</p>}</div>
          <div><label htmlFor="mcp-url" className="text-xs font-medium">Streamable HTTP URL</label><input id="mcp-url" className={input} value={draft.url} onChange={set("url")} placeholder="https://…/mcp" spellCheck={false} />{draft.url && errors.url && <p className="text-xs text-status-error">{errors.url}</p>}</div>
          <div><label htmlFor="mcp-auth" className="text-xs font-medium">Authentication</label>
            <select id="mcp-auth" className={input} value={draft.auth_kind} onChange={set("auth_kind")}>
              <option value="oauth">OAuth (sign in through the server)</option>
              <option value="api_key">API key</option>
              <option value="none">None</option>
            </select></div>
          <div><label htmlFor="mcp-scope" className="text-xs font-medium">Visible to</label>
            <select id="mcp-scope" className={input} value={draft.scope} onChange={set("scope")}>
              <option value="personal">Only me</option>
              {canShare && <option value="workspace">Everyone in this workspace</option>}
            </select></div>
          <p className="text-xs text-muted-foreground">Private and in-cluster addresses are rejected; only https is accepted.</p>
          <div className="flex gap-2">
            <button type="submit" disabled={busy || Object.keys(errors).length > 0} className="rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground disabled:opacity-60" data-testid="register-submit">Register</button>
            <button type="button" disabled={busy} onClick={onCancel} className="rounded-md border px-3 py-1.5 text-sm">Cancel</button>
          </div>
        </CardContent>
      </Card>
    </form>
  );
}
