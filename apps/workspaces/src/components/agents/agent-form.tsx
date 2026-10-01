"use client";

import { APPROVAL_MODES, LIMITS, type AgentDraft, type DraftErrors } from "@/lib/agent-editor";

export interface AgentFormProps {
  draft: AgentDraft;
  errors: DraftErrors;
  aliases: string[] | null;
  onChange: (next: AgentDraft) => void;
  slugLocked: boolean;
}

const input = "w-full rounded-md border bg-card px-2 py-1.5 text-sm outline-none focus:border-primary";

function Field({ id, label, error, hint, children }: { id: string; label: string; error?: string; hint?: string; children: React.ReactNode }) {
  return (
    <div className="space-y-1">
      <label htmlFor={id} className="text-xs font-medium">{label}</label>
      {children}
      {error ? <p className="text-xs text-status-error" data-error-for={id}>{error}</p> : hint ? <p className="text-xs text-muted-foreground">{hint}</p> : null}
    </div>
  );
}

/** Frontmatter form + prompt body with inline validation (D5). Controlled; emits a new draft on every change. */
export function AgentForm({ draft, errors, aliases, onChange, slugLocked }: AgentFormProps) {
  const set = (key: keyof AgentDraft) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) =>
    onChange({ ...draft, [key]: e.target.value });
  return (
    <form className="grid gap-4 lg:grid-cols-[22rem_1fr]" onSubmit={(e) => e.preventDefault()} data-testid="agent-form">
      <div className="space-y-3">
        <Field id="slug" label="Slug" error={errors.slug} hint="lowercase, digits, _ or -">
          <input id="slug" className={input} value={draft.slug} onChange={set("slug")} disabled={slugLocked} spellCheck={false} />
        </Field>
        <Field id="name" label="Name" error={errors.name}>
          <input id="name" className={input} value={draft.name} onChange={set("name")} maxLength={LIMITS.name + 1} />
        </Field>
        <Field id="description" label="Description" error={errors.description}>
          <textarea id="description" className={`${input} min-h-[3rem]`} value={draft.description} onChange={set("description")} />
        </Field>
        <Field id="model" label="Model alias" error={errors.model} hint={aliases ? `${aliases.length} aliases in the gateway catalog` : "catalog unavailable — checked on save"}>
          <input id="model" className={input} list="model-aliases" value={draft.model} onChange={set("model")} spellCheck={false} />
          {aliases && <datalist id="model-aliases">{aliases.map((a) => <option key={a} value={a} />)}</datalist>}
        </Field>
        <Field id="approval" label="Approval mode" error={errors.approval} hint="no bypass mode exists; the lake write floor always asks">
          <select id="approval" className={input} value={draft.approval} onChange={set("approval")}>
            {APPROVAL_MODES.map((m) => <option key={m} value={m}>{m}</option>)}
          </select>
        </Field>
        <Field id="icon" label="Icon" error={errors.icon} hint="an emoji or short glyph">
          <input id="icon" className={input} value={draft.icon} onChange={set("icon")} />
        </Field>
        <Field id="skills" label="Skills" error={errors.skills} hint="comma-separated skill slugs (see Skills); the session also loads the skills you enabled">
          <input id="skills" className={input} value={draft.skills} onChange={set("skills")} spellCheck={false} />
          <label className="mt-1 inline-flex items-center gap-2 text-xs text-muted-foreground">
            <input id="skillsExclusive" type="checkbox" checked={draft.skillsExclusive} onChange={(e) => onChange({ ...draft, skillsExclusive: e.target.checked })} />
            exclusive — load only this agent&apos;s own skills
          </label>
        </Field>
        <Field id="mcpServers" label="MCP servers" error={errors.mcpServers} hint="comma-separated server ids; the platform server is always attached">
          <input id="mcpServers" className={input} value={draft.mcpServers} onChange={set("mcpServers")} spellCheck={false} />
        </Field>
        <div className="grid grid-cols-2 gap-2">
          <Field id="toolsAllow" label="Tools: allow" error={errors.toolsAllow} hint="one glob per line">
            <textarea id="toolsAllow" className={`${input} min-h-[4rem] font-mono`} value={draft.toolsAllow} onChange={set("toolsAllow")} spellCheck={false} />
          </Field>
          <Field id="toolsDeny" label="Tools: deny" error={errors.toolsDeny} hint="one glob per line">
            <textarea id="toolsDeny" className={`${input} min-h-[4rem] font-mono`} value={draft.toolsDeny} onChange={set("toolsDeny")} spellCheck={false} />
          </Field>
        </div>
      </div>
      <Field id="prompt" label="System prompt (markdown body)" error={errors.prompt} hint={`${draft.prompt.length.toLocaleString()} / ${LIMITS.prompt.toLocaleString()} characters`}>
        <textarea id="prompt" className={`${input} min-h-[32rem] font-mono`} value={draft.prompt} onChange={set("prompt")} spellCheck={false} />
      </Field>
    </form>
  );
}
