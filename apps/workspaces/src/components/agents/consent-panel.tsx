"use client";

import { useEffect, useState } from "react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@catalyst/ui";
import { toolRiskLabel, type McpConsent } from "@/lib/agents";

export interface ConsentPanelProps {
  serverName: string;
  consent: McpConsent;
  busy: boolean;
  onAllow: (toolsHash: string, exposed: string[]) => void;
  onCancel: () => void;
}

/** D7 consent screen: every tool with its annotation-derived risk; read-only tools pre-selected;
 *  tools that changed or appeared since the last consent are flagged. */
export function ConsentPanel({ serverName, consent, busy, onAllow, onCancel }: ConsentPanelProps) {
  const [selected, setSelected] = useState<string[]>(consent.default_exposed);
  useEffect(() => { setSelected(consent.default_exposed); }, [consent.tools_hash, consent.default_exposed]);
  const toggle = (name: string, on: boolean) => setSelected((cur) => (on ? [...cur.filter((n) => n !== name), name] : cur.filter((n) => n !== name)));
  return (
    <section data-testid="consent-panel" aria-label={`Consent for ${serverName}`}>
      <Card>
        <CardHeader>
          <CardTitle><h2 className="text-base font-semibold">Allow tools from {serverName}</h2></CardTitle>
          <CardDescription>
            Only read-only tools are selected by default. Tools without annotations are treated as destructive and open-world.
            {consent.changed.length > 0 && <> <strong>{consent.changed.length} tool{consent.changed.length === 1 ? "" : "s"} changed upstream</strong> since you last consented.</>}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <ul className="space-y-2">
            {consent.tools.map((t) => {
              const risk = toolRiskLabel(t.risk);
              return (
                <li key={t.name} className="rounded-md border p-2" data-testid="consent-tool" data-tool={t.name} data-changed={t.changed ? "true" : "false"}>
                  <label className="flex items-start gap-2 text-sm">
                    <input type="checkbox" className="mt-0.5" checked={selected.includes(t.name)} disabled={busy} aria-label={`Expose ${t.name}`} onChange={(e) => toggle(t.name, e.target.checked)} />
                    <span className="min-w-0 flex-1">
                      <span className="font-mono text-xs font-medium">{t.name}</span>
                      <span className={`ml-2 text-[10px] uppercase tracking-wider ${risk.cls}`}>{risk.label}</span>
                      {t.changed && <span className="ml-2 rounded bg-status-warning/15 px-1 text-[10px] uppercase tracking-wider text-status-warning">changed</span>}
                      {t.added && consent.changed.length + consent.removed.length > 0 && <span className="ml-2 rounded bg-status-info/15 px-1 text-[10px] uppercase tracking-wider text-status-info">new</span>}
                      <span className="block text-xs text-muted-foreground">{t.description}</span>
                    </span>
                  </label>
                </li>
              );
            })}
          </ul>
          <div className="flex gap-2">
            <button type="button" disabled={busy} onClick={() => onAllow(consent.tools_hash, selected)} className="rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground disabled:opacity-60" data-testid="consent-allow">Allow selected</button>
            <button type="button" disabled={busy} onClick={onCancel} className="rounded-md border px-3 py-1.5 text-sm">Later</button>
          </div>
        </CardContent>
      </Card>
    </section>
  );
}
