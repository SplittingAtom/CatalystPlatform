"use client";

/** The Reaction builder: existing reactions on the left, a wired-graph editor
 * on the right (Event source → Match → Agent → Output), plus dry-run drawer. */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import {
  ArrowRight, Bot, Eye, FlaskConical, Plus, Power, PowerOff,
  Radio, Send, Trash2, Workflow, X, Filter,
} from "lucide-react";
import { Card, CardAction, CardContent, CardHeader, CardTitle, DialogClose, DialogTitle, EmptyState, Modal, StatusDot, useConfirm, useToast } from "@catalyst/ui";
import type { StatusDotStatus } from "@catalyst/ui";
import {
  armReaction, createReaction, deleteReaction, disarmReaction, dryRunReaction,
  getReaction, listReactions, updateReaction,
  KNOWN_STREAMS,
  type DryRunResult, type Reaction, type ReactionCreate, type ReactionStatus,
} from "@/lib/reactions";

const INPUT = "w-full rounded-md border bg-background px-2 py-1.5 text-sm";

interface FormState {
  name: string;
  description: string;
  streams: string[];
  eventTypesCsv: string;
  subjectGlob: string;
  promptTemplate: string;
  containerSlug: string;
  timeoutSeconds: number;
  dedupeKey: string;
  maxConcurrency: number;
  rateLimitPerMin: number;
  budgetTokens: string;
  deadMan: boolean;
}

const DEFAULT_FORM: FormState = {
  name: "",
  description: "",
  streams: ["events:catalog"],
  eventTypesCsv: "table.created",
  subjectGlob: "*",
  promptTemplate:
    "A new table {{subject.identifier}} was created by {{actor.name}}. Describe it via MCP and report a one-line profile. correlation {{correlation_id}}",
  containerSlug: "opencode-agent",
  timeoutSeconds: 300,
  dedupeKey: "{{correlation_id}}",
  maxConcurrency: 1,
  rateLimitPerMin: 0,
  budgetTokens: "",
  deadMan: true,
};

const SAMPLE = {
  subject: { identifier: "baseball.mlb.newtable" },
  actor: { name: "alice" },
  event_type: "table.created",
  correlation_id: "corr-123",
  data: { rows: 42 },
};

function renderTemplate(tpl: string, ctx: Record<string, unknown>): string {
  return tpl.replace(/\{\{\s*([\w.]+)\s*\}\}/g, (whole, path: string) => {
    const parts = path.split(".");
    let cur: unknown = ctx;
    for (const p of parts) {
      if (cur && typeof cur === "object" && p in (cur as Record<string, unknown>)) {
        cur = (cur as Record<string, unknown>)[p];
      } else {
        return whole; // unresolved path — leave the placeholder visible
      }
    }
    return String(cur);
  });
}

function reactionDot(status: ReactionStatus): StatusDotStatus {
  if (status === "armed") return "success";
  if (status === "tripped") return "error";
  if (status === "disarmed") return "neutral";
  return "warning"; // draft
}

function formFromReaction(r: Reaction): FormState {
  return {
    name: r.name,
    description: r.description ?? "",
    streams: r.match.streams.length ? r.match.streams : ["events:catalog"],
    eventTypesCsv: r.match.event_types.join(", "),
    subjectGlob: r.match.subject_glob ?? "*",
    promptTemplate: r.dispatch.prompt_template,
    containerSlug: r.dispatch.runtime.container_slug,
    timeoutSeconds: r.dispatch.runtime.timeout_seconds,
    dedupeKey: r.guardrails.dedupe_key ?? "",
    maxConcurrency: r.guardrails.max_concurrency,
    rateLimitPerMin: r.guardrails.rate_limit_per_min,
    budgetTokens: r.guardrails.budget_tokens != null ? String(r.guardrails.budget_tokens) : "",
    deadMan: r.guardrails.dead_man,
  };
}

function formFromSeed(seed: ReactionCreate): FormState {
  return {
    name: seed.name,
    description: seed.description ?? "",
    streams: seed.match.streams.length ? seed.match.streams : ["events:catalog"],
    eventTypesCsv: seed.match.event_types.join(", "),
    subjectGlob: seed.match.subject_glob ?? "*",
    promptTemplate: seed.dispatch.prompt_template,
    containerSlug: seed.dispatch.runtime.container_slug,
    timeoutSeconds: seed.dispatch.runtime.timeout_seconds,
    dedupeKey: seed.guardrails?.dedupe_key ?? "{{correlation_id}}",
    maxConcurrency: seed.guardrails?.max_concurrency ?? 1,
    rateLimitPerMin: seed.guardrails?.rate_limit_per_min ?? 0,
    budgetTokens: seed.guardrails?.budget_tokens != null ? String(seed.guardrails.budget_tokens) : "",
    deadMan: seed.guardrails?.dead_man ?? true,
  };
}

function buildPayload(f: FormState): ReactionCreate {
  return {
    name: f.name.trim(),
    description: f.description.trim() || undefined,
    match: {
      streams: f.streams,
      event_types: f.eventTypesCsv.split(",").map((s) => s.trim()).filter(Boolean),
      subject_glob: f.subjectGlob.trim() || "*",
    },
    dispatch: {
      prompt_template: f.promptTemplate,
      runtime: { container_slug: f.containerSlug.trim() || "opencode-agent", timeout_seconds: f.timeoutSeconds },
    },
    guardrails: {
      dedupe_key: f.dedupeKey.trim() || undefined,
      max_concurrency: f.maxConcurrency,
      rate_limit_per_min: f.rateLimitPerMin,
      budget_tokens: f.budgetTokens.trim() ? Number(f.budgetTokens) : undefined,
      dead_man: f.deadMan,
    },
  };
}

export function ReactionCanvas({ seed, onSeedConsumed }: { seed: ReactionCreate | null; onSeedConsumed: () => void }) {
  const toast = useToast();
  const confirm = useConfirm();
  const [reactions, setReactions] = useState<Reaction[] | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [form, setForm] = useState<FormState>(DEFAULT_FORM);
  const [saving, setSaving] = useState(false);
  const [dryRunning, setDryRunning] = useState(false);
  const [dryRun, setDryRun] = useState<DryRunResult | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);

  const load = useCallback(() => {
    listReactions().then(setReactions).catch((e) => toast.error((e as Error).message));
  }, [toast]);
  useEffect(() => { load(); }, [load]);

  // Seeding from the Gallery must not re-fire on every parent re-render, only
  // when `seed` actually changes — hold the callback in a ref.
  const onSeedConsumedRef = useRef(onSeedConsumed);
  onSeedConsumedRef.current = onSeedConsumed;
  useEffect(() => {
    if (!seed) return;
    setForm(formFromSeed(seed));
    setEditingId(null);
    onSeedConsumedRef.current();
  }, [seed]);

  const set = <K extends keyof FormState>(key: K, value: FormState[K]) =>
    setForm((f) => ({ ...f, [key]: value }));

  const toggleStream = (s: string) =>
    setForm((f) => ({
      ...f,
      streams: f.streams.includes(s) ? f.streams.filter((x) => x !== s) : [...f.streams, s],
    }));

  const startNew = () => { setForm(DEFAULT_FORM); setEditingId(null); };

  const selectReaction = async (id: string) => {
    try {
      const r = await getReaction(id);
      setForm(formFromReaction(r));
      setEditingId(r.id);
    } catch (e) { toast.error((e as Error).message); }
  };

  const act = useCallback(async (p: Promise<unknown>, ok: string) => {
    try { await p; toast.success(ok); load(); }
    catch (e) { toast.error((e as Error).message); }
  }, [toast, load]);

  const onDelete = async (id: string) => {
    const name = reactions?.find((r) => r.id === id)?.name;
    if (!(await confirm({
      title: name ? `Delete reaction "${name}"?` : "Delete this reaction?",
      confirmLabel: "Delete reaction",
      destructive: true,
    }))) return;
    act(deleteReaction(id), "Deleted");
  };

  const save = async () => {
    if (!form.name.trim()) { toast.error("Name is required"); return; }
    setSaving(true);
    try {
      const payload = buildPayload(form);
      if (editingId) {
        await updateReaction(editingId, payload);
        toast.success("Reaction updated");
      } else {
        const created = await createReaction(payload);
        setEditingId(created.id);
        toast.success("Reaction created — arm it to go live");
      }
      load();
    } catch (e) { toast.error((e as Error).message); }
    finally { setSaving(false); }
  };

  const runDryRun = async () => {
    if (dryRunning) return;
    if (!editingId) { toast.error("Save the reaction before dry-running it"); return; }
    setDryRunning(true);
    try {
      const res = await dryRunReaction(editingId);
      setDryRun(res);
      setDrawerOpen(true);
    } catch (e) { toast.error((e as Error).message); }
    finally { setDryRunning(false); }
  };

  const armFromDrawer = async () => {
    if (!dryRun) return;
    await act(armReaction(dryRun.reaction_id), "Armed");
    setDrawerOpen(false);
  };

  const preview = useMemo(() => renderTemplate(form.promptTemplate, SAMPLE), [form.promptTemplate]);
  const editingStatus = reactions?.find((r) => r.id === editingId)?.status;

  return (
    <div className="grid grid-cols-1 lg:grid-cols-[280px_1fr] gap-4 items-start">
      <ReactionList
        reactions={reactions}
        editingId={editingId}
        onSelect={selectReaction}
        onNew={startNew}
        onArm={(id) => act(armReaction(id), "Armed")}
        onDisarm={(id) => act(disarmReaction(id), "Disarmed")}
        onDelete={onDelete}
      />

      <div className="space-y-4">
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Workflow className="h-4 w-4 text-primary" />
              {editingId ? "Edit reaction" : "New reaction"}
            </CardTitle>
            {editingStatus && (
              <CardAction>
                <StatusDot status={reactionDot(editingStatus)} label={editingStatus} />
              </CardAction>
            )}
          </CardHeader>
          <CardContent>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <Field label="Name">
                <input value={form.name} onChange={(e) => set("name", e.target.value)} className={INPUT} placeholder="Auto-Profiler" />
              </Field>
              <Field label="Description">
                <input value={form.description} onChange={(e) => set("description", e.target.value)} className={INPUT} placeholder="what does this reaction do?" />
              </Field>
            </div>
          </CardContent>
        </Card>

        <div className="flex items-stretch gap-2 overflow-x-auto pb-1">
          <NodeCard title="Event source" icon={Radio}>
            <div className="flex flex-wrap gap-1">
              {KNOWN_STREAMS.filter((s) => s !== "events:all").map((s) => (
                <button
                  key={s}
                  onClick={() => toggleStream(s)}
                  className={`rounded-full border px-2 py-0.5 text-[10px] transition-colors ${
                    form.streams.includes(s)
                      ? "border-primary bg-primary/10 text-primary"
                      : "text-muted-foreground hover:bg-secondary"
                  }`}
                >
                  {s.replace(/^events:|^agents:/, "")}
                </button>
              ))}
            </div>
            <Field label="Event types (comma-separated)">
              <input value={form.eventTypesCsv} onChange={(e) => set("eventTypesCsv", e.target.value)} className={INPUT} placeholder="table.created" />
            </Field>
            <Field label="Subject glob">
              <input value={form.subjectGlob} onChange={(e) => set("subjectGlob", e.target.value)} className={INPUT} placeholder="*" />
            </Field>
          </NodeCard>

          <Connector />

          <NodeCard title="Match" icon={Filter}>
            <p className="text-xs text-muted-foreground">
              {form.streams.length} stream{form.streams.length === 1 ? "" : "s"} ·{" "}
              {form.eventTypesCsv.split(",").map((s) => s.trim()).filter(Boolean).length || "any"} event type(s)
            </p>
            <p className="text-xs font-mono text-muted-foreground truncate">glob: {form.subjectGlob || "*"}</p>
            <p className="text-xs text-muted-foreground">
              Fires when a selected stream emits a matching event type whose subject matches the glob.
            </p>
          </NodeCard>

          <Connector />

          <NodeCard title="Agent" icon={Bot}>
            <Field label="Container">
              <input value={form.containerSlug} onChange={(e) => set("containerSlug", e.target.value)} className={INPUT} placeholder="opencode-agent" />
            </Field>
            <Field label="Timeout (seconds)">
              <input type="number" min={1} value={form.timeoutSeconds}
                onChange={(e) => set("timeoutSeconds", Number(e.target.value) || 0)} className={INPUT} />
            </Field>
            <Field label="Prompt template">
              <textarea value={form.promptTemplate} onChange={(e) => set("promptTemplate", e.target.value)}
                rows={4} className={`${INPUT} font-mono resize-y`} />
            </Field>
            <div className="rounded-md border bg-background/50 p-2 space-y-1">
              <div className="flex items-center gap-1 text-[10px] uppercase text-muted-foreground">
                <Eye className="h-3 w-3" /> reveal (sample event)
              </div>
              <pre className="text-xs whitespace-pre-wrap break-words">{preview}</pre>
            </div>
          </NodeCard>

          <Connector />

          <NodeCard title="Output" icon={Send}>
            <p className="text-xs font-mono text-status-success">→ agents:results</p>
            <Field label="Dedupe key">
              <input value={form.dedupeKey} onChange={(e) => set("dedupeKey", e.target.value)} className={INPUT} />
            </Field>
            <div className="grid grid-cols-2 gap-2">
              <Field label="Max concurrency">
                <input type="number" min={0} value={form.maxConcurrency}
                  onChange={(e) => set("maxConcurrency", Number(e.target.value) || 0)} className={INPUT} />
              </Field>
              <Field label="Rate limit /min">
                <input type="number" min={0} value={form.rateLimitPerMin}
                  onChange={(e) => set("rateLimitPerMin", Number(e.target.value) || 0)} className={INPUT} />
              </Field>
            </div>
            <Field label="Budget tokens (optional)">
              <input type="number" min={0} value={form.budgetTokens}
                onChange={(e) => set("budgetTokens", e.target.value)} className={INPUT} placeholder="unlimited" />
            </Field>
            <label className="flex items-center gap-1.5 text-xs">
              <input type="checkbox" checked={form.deadMan} onChange={(e) => set("deadMan", e.target.checked)} />
              Dead-man switch
            </label>
          </NodeCard>
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          <button onClick={save} disabled={saving}
            className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90 disabled:opacity-50">
            {saving ? "Saving…" : editingId ? "Save changes" : "Create reaction"}
          </button>
          {/* aria-disabled while running: a disabled button drops focus, so the
              panel could not give it back on close. */}
          <button onClick={runDryRun} disabled={!editingId} aria-disabled={dryRunning}
            className="inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm hover:bg-secondary disabled:opacity-50 aria-disabled:opacity-50">
            <FlaskConical className="h-3.5 w-3.5" /> {dryRunning ? "Running…" : "Dry-run"}
          </button>
          {!editingId && <span className="text-xs text-muted-foreground">save first to dry-run or arm</span>}
        </div>
      </div>

      {drawerOpen && dryRun && <DryRunDrawer result={dryRun} onClose={() => setDrawerOpen(false)} onArm={armFromDrawer} />}
    </div>
  );
}

function NodeCard({ title, icon: Icon, children }: { title: string; icon: typeof Radio; children: ReactNode }) {
  return (
    <Card className="py-4 gap-3 w-64 flex-shrink-0">
      <CardHeader className="px-4">
        <CardTitle className="flex items-center gap-1.5 text-sm">
          <Icon className="h-4 w-4 text-primary" /> {title}
        </CardTitle>
      </CardHeader>
      <CardContent className="px-4 space-y-2.5">
        {children}
      </CardContent>
    </Card>
  );
}

function Connector() {
  return <ArrowRight className="h-4 w-4 text-muted-foreground flex-shrink-0 self-center mt-6" />;
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="block text-xs">
      <span className="block text-muted-foreground mb-1">{label}</span>
      {children}
    </label>
  );
}

function ReactionList({ reactions, editingId, onSelect, onNew, onArm, onDisarm, onDelete }: {
  reactions: Reaction[] | null;
  editingId: string | null;
  onSelect: (id: string) => void;
  onNew: () => void;
  onArm: (id: string) => void;
  onDisarm: (id: string) => void;
  onDelete: (id: string) => void;
}) {
  return (
    <Card className="py-0 gap-0 overflow-hidden">
      <div className="flex items-center gap-2 px-3 py-2 border-b">
        <span className="text-sm font-medium">Reactions</span>
        <button onClick={onNew} className="ml-auto inline-flex items-center gap-1 rounded-md border px-2 py-1 text-xs hover:bg-secondary">
          <Plus className="h-3 w-3" /> New
        </button>
      </div>
      {reactions === null ? (
        <p className="text-sm text-muted-foreground p-3">Loading…</p>
      ) : reactions.length === 0 ? (
        <EmptyState icon={<Workflow />} title="No reactions yet"
          description="Fork a recipe from the Gallery or build one from scratch." />
      ) : (
        <ul className="divide-y max-h-[70vh] overflow-y-auto">
          {reactions.map((r) => (
            <li key={r.id} className={`px-3 py-2.5 text-sm ${editingId === r.id ? "bg-secondary" : ""}`}>
              <button onClick={() => onSelect(r.id)} className="w-full text-left space-y-1">
                <span className="flex items-center gap-2">
                  <StatusDot status={reactionDot(r.status)} label={r.status} />
                  <span className="font-medium truncate">{r.name}</span>
                </span>
                <span className="block text-xs text-muted-foreground">
                  {r.spawn_count} spawn{r.spawn_count === 1 ? "" : "s"} · {r.status}
                </span>
              </button>
              <div className="flex items-center gap-1 mt-1.5">
                {r.status === "armed" || r.status === "tripped" ? (
                  <button onClick={() => onDisarm(r.id)}
                    className="inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-xs hover:bg-secondary">
                    <PowerOff className="h-3 w-3" /> Disarm
                  </button>
                ) : (
                  <button onClick={() => onArm(r.id)}
                    className="inline-flex items-center gap-1 rounded border border-status-success/40 text-status-success px-1.5 py-0.5 text-xs hover:bg-status-success/10">
                    <Power className="h-3 w-3" /> Arm
                  </button>
                )}
                <button onClick={() => onDelete(r.id)} className="ml-auto p-1 rounded hover:bg-secondary text-status-error">
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function DryRunDrawer({ result, onClose, onArm }: { result: DryRunResult; onClose: () => void; onArm: () => void }) {
  return (
    <Modal onClose={onClose} closeOnOutsideClick side="right" className="max-w-lg">
      <div className="flex items-center gap-2 p-3 border-b">
        <FlaskConical className="h-4 w-4 text-primary" />
        <DialogTitle className="text-base leading-normal truncate">Dry run — {result.reaction_name}</DialogTitle>
        <DialogClose className="ml-auto p-1 rounded hover:bg-secondary" aria-label="Close"><X className="h-4 w-4" /></DialogClose>
      </div>
      <div className="p-4 space-y-3 overflow-y-auto flex-1">
        <div className="rounded-md border p-3">
          <div className="text-2xl font-semibold tabular-nums">{result.would_spawn}</div>
          <div className="text-xs text-muted-foreground">would spawn (of {result.scanned} scanned)</div>
        </div>
        <p className="text-xs text-muted-foreground italic">
          {result.note || "No agents were spawned — this is a preview against historical events."}
        </p>
        {result.matches.length === 0 ? (
          <EmptyState icon={<FlaskConical />} title="No historical matches"
            description="Nothing in the recent event log matched this reaction's filters." />
        ) : (
          <ul className="space-y-2">
            {result.matches.map((m, i) => (
              <li key={i} className="rounded-md border p-2.5 space-y-1">
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <span className="font-medium">{m.event_type}</span>
                  <span className="text-muted-foreground">{m.stream}</span>
                  <span className="ml-auto text-muted-foreground">{m.timestamp}</span>
                </div>
                <div className="text-xs text-muted-foreground font-mono truncate">{m.subject}</div>
                <div className="flex items-center gap-1 text-xs">
                  {m.actor?.type === "agent" && <Bot className="h-3 w-3 text-primary" />}
                  <span>{m.actor?.name}</span>
                </div>
                <pre className="rounded bg-background/50 border p-2 text-xs whitespace-pre-wrap break-words">{m.rendered_prompt}</pre>
                {m.missing_fields.length > 0 && (
                  <p className="text-xs text-status-warning">missing: {m.missing_fields.join(", ")}</p>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
      <div className="p-3 border-t">
        <button onClick={onArm}
          className="w-full inline-flex items-center justify-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90">
          <Power className="h-3.5 w-3.5" /> Arm this Reaction
        </button>
      </div>
    </Modal>
  );
}
