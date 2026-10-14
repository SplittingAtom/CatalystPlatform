"use client";

import { Eye, GitFork, Pencil, Trash2 } from "lucide-react";
import { isSkillDefaultOn, isSkillEnabled, type SkillRow } from "@/lib/agents";

export interface SkillListProps {
  skills: SkillRow[];
  enabledIds: string[];
  /** Default-on skills this user turned off (any version id of the family). */
  disabledIds?: string[];
  busy: boolean;
  onToggle: (skill: SkillRow, on: boolean) => void;
  onEdit: (skill: SkillRow) => void;
  onDeprecate: (skill: SkillRow) => void;
  /** Copy a read-only skill (catalog, repo-sourced) into a personal skill the user can edit. */
  onFork?: (skill: SkillRow) => void;
  /** Open the read-only viewer (every file of the bundle). */
  onView?: (skill: SkillRow) => void;
}

/** Catalog skills are seeded by the platform and repo-sourced ones are owned by git: neither is edited here. */
export function isSkillEditable(s: Pick<SkillRow, "scope" | "source">): boolean {
  return s.scope !== "catalog" && s.source !== "repo";
}

const ACTION = "inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-xs hover:bg-secondary/60";

const SCOPE_LABEL = { personal: "mine", workspace: "shared", catalog: "catalog" } as const;

/** Effective skills by scope with the per-user enable toggle (D6). */
export function SkillList({ skills, enabledIds, disabledIds = [], busy, onToggle, onEdit, onDeprecate, onFork, onView }: SkillListProps) {
  if (skills.length === 0) return <p className="text-sm text-muted-foreground" data-testid="skill-list">No skills yet — the catalog seeds one at startup.</p>;
  return (
    <ul className="space-y-2" data-testid="skill-list">
      {skills.map((s) => (
        <li key={s.id} className="rounded-md border bg-card p-3" data-testid={`skill-${s.scope}`} data-slug={s.slug}>
          <div className="flex items-center gap-2">
            <label className="inline-flex items-center gap-2 text-sm font-medium">
              <input type="checkbox" checked={isSkillEnabled(s, enabledIds, disabledIds)} disabled={busy} aria-label={`Enable ${s.name}`} onChange={(e) => onToggle(s, e.target.checked)} />
              {s.name}
            </label>
            {s.source === "agent" && (
              <span className="rounded-full border px-1.5 text-[10px] uppercase tracking-wider text-muted-foreground" title="Written by your agent on its pod and imported here" data-testid="by-agent">by your agent</span>
            )}
            {isSkillDefaultOn(s) && (
              <span className="rounded-full border border-primary/40 px-1.5 text-[10px] uppercase tracking-wider text-primary" title="On for every user until they turn it off" data-testid="default-on">default on</span>
            )}
            <span className="ml-auto text-[10px] uppercase tracking-wider text-muted-foreground">{SCOPE_LABEL[s.scope]} · v{s.version}</span>
            {onView && (
              <button type="button" onClick={() => onView(s)} aria-label={`View ${s.name}`} title="Read SKILL.md and every bundled file" className={ACTION}><Eye className="h-3.5 w-3.5" /> View</button>
            )}
            {isSkillEditable(s) ? (
              <>
                <button type="button" onClick={() => onEdit(s)} aria-label={`Edit ${s.name}`} title="Edit as a new version" className={ACTION}><Pencil className="h-3.5 w-3.5" /> Edit</button>
                <button type="button" onClick={() => onDeprecate(s)} aria-label={`Deprecate ${s.name}`} title="Retire this skill" className={ACTION}><Trash2 className="h-3.5 w-3.5" /> Deprecate</button>
              </>
            ) : onFork ? (
              <button type="button" onClick={() => onFork(s)} aria-label={`Fork ${s.name}`}
                      title={s.scope === "catalog" ? "Catalog skills are read-only — fork a copy you can edit" : "Repo-sourced skills are edited in git — fork a copy you can edit here"}
                      className={ACTION}><GitFork className="h-3.5 w-3.5" /> Fork</button>
            ) : null}
          </div>
          <p className="mt-1 text-xs text-muted-foreground">{s.description}</p>
          <p className="mt-1 text-[11px] text-muted-foreground">{(s.frontmatter.files as string[] | undefined)?.join(" · ") ?? "SKILL.md"}</p>
        </li>
      ))}
    </ul>
  );
}
