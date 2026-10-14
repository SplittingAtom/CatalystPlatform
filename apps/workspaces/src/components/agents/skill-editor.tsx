"use client";

import { Plus, Save, X } from "lucide-react";

export interface SkillDraft {
  slug: string;
  /** Relative path → text (SKILL.md at the root, scripts/…, resources/…). */
  files: Record<string, string>;
}

export interface SkillEditorProps {
  draft: SkillDraft;
  slugLocked: boolean;
  busy: boolean;
  onChange: (next: SkillDraft) => void;
  onSave: (draft: SkillDraft) => void;
  onCancel: () => void;
}

const SLUG_RE = /^[a-z0-9][a-z0-9_-]{0,127}$/;
// mirrors core/compute/agent_skills._check_path: plain names (no hidden entries, no traversal), at most 6 deep
const PATH_RE = /^(SKILL\.md|[A-Za-z0-9_][A-Za-z0-9._-]*(\/[A-Za-z0-9_][A-Za-z0-9._-]*){0,5})$/;
/** `---` block, then at least one non-blank instruction line. */
const hasInstructions = (md: string): boolean => {
  const parts = md.split(/\n---[ \t]*(?:\n|$)/);
  return parts.length >= 2 && parts.slice(1).join("\n").trim().length > 0;
};

/** Inline validation mirroring the control plane's bundle rules (SKILL.md frontmatter, safe paths). */
export function validateSkillDraft(d: SkillDraft): Record<string, string> {
  const errors: Record<string, string> = {};
  if (!SLUG_RE.test(d.slug)) errors.slug = "slug must be lowercase letters, digits, _ or -";
  const md = d.files["SKILL.md"] ?? "";
  if (!md.trim()) errors["SKILL.md"] = "SKILL.md is required";
  else if (!/^---\s*\n/.test(md)) errors["SKILL.md"] = "SKILL.md must start with a --- YAML frontmatter block";
  else if (!/\nname:\s*\S/.test(md) || !/\ndescription:\s*\S/.test(md)) errors["SKILL.md"] = "frontmatter needs name and description";
  else if (!hasInstructions(md)) errors["SKILL.md"] = "add instructions after the frontmatter";
  for (const path of Object.keys(d.files)) {
    if (!PATH_RE.test(path)) errors[path] = "plain file and directory names only (no hidden entries, no traversal, at most 6 levels)";
  }
  if (Object.keys(d.files).length > 50) errors.files = "at most 50 files";
  return errors;
}

export function SkillEditor({ draft, slugLocked, busy, onChange, onSave, onCancel }: SkillEditorProps) {
  const errors = validateSkillDraft(draft);
  const valid = Object.keys(errors).length === 0;
  const setFile = (path: string, content: string) => onChange({ ...draft, files: { ...draft.files, [path]: content } });
  const rename = (from: string, to: string) => {
    const files = Object.fromEntries(Object.entries(draft.files).map(([k, v]) => [k === from ? to : k, v]));
    onChange({ ...draft, files });
  };
  const remove = (path: string) => {
    const files = Object.fromEntries(Object.entries(draft.files).filter(([k]) => k !== path));
    onChange({ ...draft, files });
  };
  const add = () => {
    let i = 1;
    while (draft.files[`scripts/new-${i}.sh`] !== undefined) i += 1;
    setFile(`scripts/new-${i}.sh`, "#!/bin/sh\n");
  };
  const input = "w-full rounded-md border bg-card px-2 py-1.5 text-sm outline-none focus:border-primary";
  return (
    <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); if (valid) onSave(draft); }} data-testid="skill-editor">
      <div>
        <label htmlFor="skill-slug" className="text-xs font-medium">Slug</label>
        <input id="skill-slug" className={input} value={draft.slug} disabled={slugLocked} onChange={(e) => onChange({ ...draft, slug: e.target.value })} spellCheck={false} />
        {errors.slug && <p className="text-xs text-status-error" data-error-for="slug">{errors.slug}</p>}
      </div>
      {Object.entries(draft.files).map(([path, content]) => (
        <div key={path} className="space-y-1 rounded-md border bg-card p-2" data-testid="skill-file" data-path={path}>
          <div className="flex items-center gap-2">
            {path === "SKILL.md" ? (
              <span className="text-xs font-medium">SKILL.md</span>
            ) : (
              <input aria-label="File path" className={`${input} font-mono`} value={path} onChange={(e) => rename(path, e.target.value)} spellCheck={false} />
            )}
            {path !== "SKILL.md" && (
              <button type="button" onClick={() => remove(path)} aria-label={`Remove ${path}`} className="rounded p-1 hover:bg-secondary"><X className="h-3.5 w-3.5" /></button>
            )}
          </div>
          <textarea aria-label={`Content of ${path}`} className={`${input} min-h-[8rem] font-mono`} value={content} onChange={(e) => setFile(path, e.target.value)} spellCheck={false} />
          {errors[path] && <p className="text-xs text-status-error" data-error-for={path}>{errors[path]}</p>}
        </div>
      ))}
      <div className="flex items-center gap-2">
        <button type="button" onClick={add} className="inline-flex items-center gap-1 rounded-md border px-2 py-1 text-xs"><Plus className="h-3.5 w-3.5" /> Add file</button>
        <span className="ml-auto" />
        <button type="button" onClick={onCancel} className="rounded-md border px-3 py-1.5 text-sm">Cancel</button>
        <button type="submit" disabled={busy || !valid} className="inline-flex items-center gap-1 rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground disabled:opacity-50" data-testid="save-skill">
          <Save className="h-4 w-4" /> {slugLocked ? "Save new version" : "Create"}
        </button>
      </div>
    </form>
  );
}
