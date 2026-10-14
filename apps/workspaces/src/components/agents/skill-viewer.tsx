"use client";

import { useMemo, useState } from "react";
import { Eye, FileText, GitFork, Pencil, X } from "lucide-react";
import { CodeEditor } from "@catalyst/ui";
import { renderMarkdown } from "@/lib/markdown";
import { isSkillDefaultOn, type SkillFiles, type SkillRow } from "@/lib/agents";

export interface SkillViewerProps {
  skill: SkillRow;
  files: SkillFiles;
  onClose: () => void;
  /** Present when the viewer may hand off to the editor (own skills) or fork (read-only ones). */
  onEdit?: (skill: SkillRow) => void;
  onFork?: (skill: SkillRow) => void;
}

const SCOPE_LABEL = { personal: "mine", workspace: "shared", catalog: "catalog" } as const;

/** SKILL.md first, then the rest grouped by directory. */
export function orderSkillFiles(files: SkillFiles): string[] {
  return Object.keys(files).sort((a, b) => (a === "SKILL.md" ? -1 : b === "SKILL.md" ? 1 : a.localeCompare(b)));
}

/** A markdown file's leading `---` YAML block and the body after it (frontmatter is shown as metadata, not prose). */
export function splitFrontmatter(md: string): { frontmatter: string | null; body: string } {
  const m = /^---\s*\n([\s\S]*?)\n---\s*\n?([\s\S]*)$/.exec(md.replace(/^\uFEFF/, ""));
  return m ? { frontmatter: m[1], body: m[2] } : { frontmatter: null, body: md };
}

const bytes = (s: string) => new TextEncoder().encode(s).length;
const fmtBytes = (n: number) => (n < 1024 ? `${n} B` : `${(n / 1024).toFixed(1)} KB`);

/** Read-only view of a whole skill bundle: every file, SKILL.md rendered or as source. */
export function SkillViewer({ skill, files, onClose, onEdit, onFork }: SkillViewerProps) {
  const paths = useMemo(() => orderSkillFiles(files), [files]);
  const [selected, setSelected] = useState<string>(paths[0] ?? "SKILL.md");
  const [rendered, setRendered] = useState(true);
  const path = files[selected] !== undefined ? selected : paths[0];
  const content = files[path] ?? "";
  const isMd = path.endsWith(".md") || path.endsWith(".markdown");
  const { frontmatter, body } = useMemo(() => (isMd ? splitFrontmatter(content) : { frontmatter: null, body: content }), [isMd, content]);
  const total = paths.reduce((n, p) => n + bytes(files[p] ?? ""), 0);
  return (
    <section className="space-y-3" data-testid="skill-viewer" data-slug={skill.slug}>
      <div className="flex flex-wrap items-start gap-2">
        <div className="min-w-0 flex-1">
          <h2 className="inline-flex items-center gap-2 text-lg font-semibold"><Eye className="h-5 w-5 text-primary" /> {skill.name}
            <span className="rounded-full border px-1.5 text-[10px] uppercase tracking-wider text-muted-foreground">{SCOPE_LABEL[skill.scope]} · v{skill.version}</span>
            {isSkillDefaultOn(skill) && <span className="rounded-full border border-primary/40 px-1.5 text-[10px] uppercase tracking-wider text-primary">default on</span>}
          </h2>
          <p className="mt-0.5 text-sm text-muted-foreground">{skill.description}</p>
          <p className="mt-0.5 text-[11px] text-muted-foreground">{paths.length} file{paths.length === 1 ? "" : "s"} · {fmtBytes(total)} · slug <code className="font-mono">{skill.slug}</code> · source {skill.source}</p>
        </div>
        <div className="flex items-center gap-1">
          {onEdit && <button type="button" onClick={() => onEdit(skill)} className="inline-flex items-center gap-1 rounded-md border px-2 py-1 text-xs hover:bg-secondary/60"><Pencil className="h-3.5 w-3.5" /> Edit</button>}
          {onFork && <button type="button" onClick={() => onFork(skill)} className="inline-flex items-center gap-1 rounded-md border px-2 py-1 text-xs hover:bg-secondary/60"><GitFork className="h-3.5 w-3.5" /> Fork</button>}
          <button type="button" onClick={onClose} aria-label="Close viewer" className="rounded-md border p-1 hover:bg-secondary/60"><X className="h-3.5 w-3.5" /></button>
        </div>
      </div>
      <div className="grid gap-3 md:grid-cols-[14rem_1fr]">
        <ul className="max-h-[70vh] space-y-0.5 overflow-auto rounded-md border bg-card p-1" aria-label="Skill files" data-testid="skill-files">
          {paths.map((p) => (
            <li key={p}>
              <button type="button" onClick={() => setSelected(p)} aria-current={p === path ? "true" : undefined}
                      className={`flex w-full items-center gap-1.5 rounded px-2 py-1 text-left font-mono text-xs ${p === path ? "bg-primary/10 text-primary" : "hover:bg-secondary/60"}`}>
                <FileText className="h-3.5 w-3.5 shrink-0" /> <span className="truncate">{p}</span>
                <span className="ml-auto text-[10px] text-muted-foreground">{fmtBytes(bytes(files[p] ?? ""))}</span>
              </button>
            </li>
          ))}
        </ul>
        <div className="min-w-0 space-y-1">
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <span className="font-mono">{path}</span>
            {isMd && (
              <span className="ml-auto inline-flex rounded-md border text-[11px]">
                <button type="button" onClick={() => setRendered(true)} className={`px-2 py-0.5 ${rendered ? "bg-primary/10 text-primary" : ""}`}>Rendered</button>
                <button type="button" onClick={() => setRendered(false)} className={`px-2 py-0.5 ${rendered ? "" : "bg-primary/10 text-primary"}`}>Source</button>
              </span>
            )}
          </div>
          {isMd && rendered ? (
            <div className="space-y-2">
              {frontmatter && (
                <pre className="overflow-auto rounded-md border bg-secondary/40 px-3 py-2 text-xs text-muted-foreground" data-testid="skill-frontmatter" aria-label="Frontmatter">{frontmatter}</pre>
              )}
              <div className="prose prose-sm max-w-none rounded-md border bg-card p-4 dark:prose-invert" data-testid="skill-rendered" dangerouslySetInnerHTML={{ __html: renderMarkdown(body) }} />
            </div>
          ) : (
            <CodeEditor value={content} filename={path} readOnly height="70vh" />
          )}
        </div>
      </div>
    </section>
  );
}
