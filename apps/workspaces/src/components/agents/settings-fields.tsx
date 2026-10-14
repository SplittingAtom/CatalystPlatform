"use client";

import { useEffect, useState } from "react";
import type { EffectiveSettings, SettingsPatch, SettingsSource } from "@/lib/agents";
import { APPROVAL_MODES } from "@/lib/agent-editor";

const SOURCE_LABEL: Record<SettingsSource, string> = {
  platform: "platform default", workspace: "inherited from workspace", user_global: "your default", user_workspace: "your override for this workspace",
};
const SOURCE_CLS: Record<SettingsSource, string> = {
  platform: "bg-muted text-muted-foreground", workspace: "bg-status-info/15 text-status-info", user_global: "bg-primary/10 text-primary", user_workspace: "bg-status-success/15 text-status-success",
};

export function ProvenanceBadge({ source }: { source: SettingsSource }) {
  return <span className={`rounded px-1.5 py-0.5 text-[10px] uppercase tracking-wider ${SOURCE_CLS[source]}`} data-source={source}>{SOURCE_LABEL[source]}</span>;
}

export interface SettingsFieldsProps {
  workspaceRef: string;
  effective: EffectiveSettings;
  /** The user's per-workspace override row (null = none). */
  override: Record<string, unknown> | null;
  aliases: string[];
  /** Rejects when the write failed (the toggle rolls back). */
  onWrite: (level: "user_global" | "user_workspace", patch: SettingsPatch) => Promise<void>;
  /** A write or reload is in flight: controls are disabled to keep writes ordered. */
  pending?: boolean;
}

const EDITABLE = ["default_model", "approval_mode"] as const;

/** Effective settings with provenance badges; the per-workspace toggle switches the
 * editable fields between the user-global level and an override for this workspace. */
export function SettingsFields({ workspaceRef, effective, override, aliases, onWrite, pending = false }: SettingsFieldsProps) {
  const hasOverride = Boolean(override && EDITABLE.some((k) => override[k] != null));
  const [perWorkspace, setPerWorkspace] = useState(hasOverride);
  useEffect(() => setPerWorkspace(hasOverride), [hasOverride]);
  const level = perWorkspace ? "user_workspace" : "user_global";
  const f = effective.fields;
  const valueOf = (k: string): string => {
    const v = f[k]?.value;
    return v == null ? "" : Array.isArray(v) ? (v.length ? v.join(", ") : "none") : typeof v === "object" ? JSON.stringify(v) : String(v);
  };

  return (
    <div className="space-y-4" data-testid="settings-fields">
      <label className="flex items-center gap-2 rounded-md border bg-card px-3 py-2 text-sm">
        <input type="checkbox" checked={perWorkspace} disabled={pending} data-testid="per-workspace-toggle"
          onChange={async (e) => {
            const on = e.target.checked;
            setPerWorkspace(on);
            if (!on && hasOverride) {
              try {
                await onWrite("user_workspace", { default_model: null, approval_mode: null }); // clear → inherit
              } catch {
                setPerWorkspace(true); // the override still applies: keep the UI truthful
              }
            }
          }} />
        Override for <code className="font-medium">{workspaceRef}</code> only
        <span className="ml-auto text-xs text-muted-foreground">{perWorkspace ? "edits write your per-workspace override" : "edits write your defaults for every workspace"}</span>
      </label>

      <div className="grid gap-3 md:grid-cols-2">
        <Row label="Default model" k="default_model" source={f.default_model?.source}>
          <select aria-label="Default model" disabled={pending} className="w-full rounded-md border bg-card px-2 py-1.5 text-sm disabled:opacity-60" value={valueOf("default_model")}
            onChange={(e) => onWrite(level, { default_model: e.target.value }).catch(() => undefined)}>
            {[valueOf("default_model"), ...aliases.filter((a) => a !== valueOf("default_model"))].map((a) => <option key={a} value={a}>{a}</option>)}
          </select>
        </Row>
        <Row label="Approval mode" k="approval_mode" source={f.approval_mode?.source}>
          <select aria-label="Approval mode" disabled={pending} className="w-full rounded-md border bg-card px-2 py-1.5 text-sm disabled:opacity-60" value={valueOf("approval_mode")}
            onChange={(e) => onWrite(level, { approval_mode: e.target.value as SettingsPatch["approval_mode"] }).catch(() => undefined)}>
            {APPROVAL_MODES.map((m) => <option key={m} value={m}>{m}</option>)}
          </select>
          <p className="text-xs text-muted-foreground">Stricter wins across levels: a workspace `ask-all` cannot be relaxed here.</p>
        </Row>
        <Row label="Default agent" k="default_agent_id" source={f.default_agent_id?.source}>
          <p className="text-sm">{valueOf("default_agent_id") || "none (plain Pi)"}</p>
        </Row>
        <Row label="Enabled skills" k="enabled_skills" source={f.enabled_skills?.source}>
          <p className="text-sm">{valueOf("enabled_skills") || "none"} <a href="/agents/skills" className="text-xs text-primary">manage skills</a></p>
        </Row>
        <Row label="Default-on skills you turned off" k="disabled_skills" source={f.disabled_skills?.source}>
          <p className="text-sm">{valueOf("disabled_skills") || "none"} <a href="/agents/skills" className="text-xs text-primary">manage skills</a></p>
        </Row>
        <Row label="Enabled MCP connections" k="enabled_connections" source={f.enabled_connections?.source}>
          <p className="text-sm">{valueOf("enabled_connections") || "none"} <a href="/agents/connections" className="text-xs text-primary">manage connections</a></p>
        </Row>
      </div>
      <p className="text-xs text-muted-foreground">Precedence: {effective.precedence.join(" › ")}</p>
    </div>
  );
}

function Row({ label, k, source, children }: { label: string; k: string; source: SettingsSource | undefined; children: React.ReactNode }) {
  return (
    <div className="space-y-1 rounded-md border bg-card p-3" data-field={k}>
      <div className="flex items-center gap-2">
        <span className="text-xs font-medium">{label}</span>
        {source && <span className="ml-auto"><ProvenanceBadge source={source} /></span>}
      </div>
      {children}
    </div>
  );
}
