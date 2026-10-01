"use client";

import { Pencil, Trash2 } from "lucide-react";
import type { SkillRow } from "@/lib/agents";

export interface SkillListProps {
  skills: SkillRow[];
  enabledIds: string[];
  busy: boolean;
  onToggle: (skill: SkillRow, on: boolean) => void;
  onEdit: (skill: SkillRow) => void;
  onDeprecate: (skill: SkillRow) => void;
}

const SCOPE_LABEL = { personal: "mine", workspace: "shared", catalog: "catalog" } as const;

/** Effective skills by scope with the per-user enable toggle (D6). */
export function SkillList({ skills, enabledIds, busy, onToggle, onEdit, onDeprecate }: SkillListProps) {
  if (skills.length === 0) return <p className="text-sm text-muted-foreground" data-testid="skill-list">No skills yet — the catalog seeds one at startup.</p>;
  const enabled = new Set(enabledIds);
  return (
    <ul className="space-y-2" data-testid="skill-list">
      {skills.map((s) => (
        <li key={s.id} className="rounded-md border bg-card p-3" data-testid={`skill-${s.scope}`} data-slug={s.slug}>
          <div className="flex items-center gap-2">
            <label className="inline-flex items-center gap-2 text-sm font-medium">
              <input type="checkbox" checked={enabled.has(s.id)} disabled={busy} aria-label={`Enable ${s.name}`} onChange={(e) => onToggle(s, e.target.checked)} />
              {s.name}
            </label>
            <span className="ml-auto text-[10px] uppercase tracking-wider text-muted-foreground">{SCOPE_LABEL[s.scope]} · v{s.version}</span>
            {s.scope !== "catalog" && s.source !== "repo" && (
              <>
                <button type="button" onClick={() => onEdit(s)} aria-label={`Edit ${s.name}`} className="rounded p-0.5 hover:bg-secondary"><Pencil className="h-3.5 w-3.5" /></button>
                <button type="button" onClick={() => onDeprecate(s)} aria-label={`Deprecate ${s.name}`} className="rounded p-0.5 hover:bg-secondary"><Trash2 className="h-3.5 w-3.5" /></button>
              </>
            )}
          </div>
          <p className="mt-1 text-xs text-muted-foreground">{s.description}</p>
          <p className="mt-1 text-[11px] text-muted-foreground">{(s.frontmatter.files as string[] | undefined)?.join(" · ") ?? "SKILL.md"}</p>
        </li>
      ))}
    </ul>
  );
}
