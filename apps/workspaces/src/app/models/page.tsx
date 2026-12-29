"use client";

import { useEffect, useRef, useState } from "react";
import { BrainCircuit, Check, Copy } from "lucide-react";
import { Card, CardAction, CardContent, CardHeader, CardTitle, StatusDot } from "@catalyst/ui";
import { AppNav } from "@/components/app-nav";
import { SettingsBackLink } from "@/components/settings-back-link";
import {
  getMe, getModelsCatalog, getModelsUsage,
  getModelsObserveSummary, getModelsObserveLogs,
  type ModelsCatalog, type ModelsUsage, type UsageRow,
  type ModelsObserveSummary, type ModelsLogEntry,
} from "@/lib/api";

const TIER_LABELS: Record<string, string> = {
  small: "Fast",
  large: "Reasoning",
  "agentic-coding": "Agentic coding",
  embeddings: "Embeddings",
};

/** Copy-paste snippets per editor, on the env vars the compute service
 * injects at spin-up (OPENAI_BASE_URL / OPENAI_API_KEY / ANTHROPIC_BASE_URL /
 * ANTHROPIC_AUTH_TOKEN / CATALYST_MODELS_URL). */
const SNIPPETS: Array<{ key: string; label: string; code: string }> = [
  {
    key: "openai",
    label: "OpenAI SDK (Python)",
    code: `from openai import OpenAI

client = OpenAI()  # reads OPENAI_BASE_URL + OPENAI_API_KEY from the container env
resp = client.chat.completions.create(
    model="catalyst/fast",
    messages=[{"role": "user", "content": "Hello from my notebook"}],
    max_tokens=600,
)
print(resp.choices[0].message.content)`,
  },
  {
    key: "anthropic",
    label: "Anthropic SDK (Python)",
    code: `from anthropic import Anthropic

client = Anthropic()  # reads ANTHROPIC_BASE_URL + ANTHROPIC_AUTH_TOKEN from the container env
msg = client.messages.create(
    model="catalyst/code",
    max_tokens=800,
    messages=[{"role": "user", "content": "Write a haiku about Iceberg tables"}],
)
print("".join(b.text for b in msg.content if b.type == "text"))`,
  },
  {
    key: "claude-code",
    label: "Claude Code",
    code: `# ANTHROPIC_BASE_URL + ANTHROPIC_AUTH_TOKEN are already set in the container.
claude --model catalyst/code`,
  },
  {
    key: "curl",
    label: "curl",
    code: `curl -s "$CATALYST_MODELS_URL/v1/chat/completions" \\
  -H "Authorization: Bearer $OPENAI_API_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{"model": "catalyst/fast", "max_tokens": 600,
       "messages": [{"role": "user", "content": "Hello"}]}'`,
  },
];

export default function ModelsPage() {
  const [view, setView] = useState<"catalog" | "usage" | "live">("catalog");
  const [catalog, setCatalog] = useState<ModelsCatalog | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [isAdmin, setIsAdmin] = useState<boolean | null>(null);

  useEffect(() => {
    getModelsCatalog().then(setCatalog).catch((e) => setError((e as Error).message));
    getMe().then((m) => setIsAdmin(m.is_admin)).catch(() => setIsAdmin(false));
  }, []);

  // "Live" is admin-only — hide the tab entirely for non-admins.
  const tabs: Array<"catalog" | "usage" | "live"> =
    isAdmin ? ["catalog", "usage", "live"] : ["catalog", "usage"];

  return (
    <AppNav active="models">
      <SettingsBackLink />
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold flex items-center gap-2">
          <BrainCircuit className="h-6 w-6 text-primary" /> AI Model Gateway
        </h1>
        {catalog && (
          <span className="inline-flex items-center gap-2 text-sm text-muted-foreground">
            <StatusDot status={catalog.gateway.healthy ? "success" : "error"}
              pulse={catalog.gateway.healthy} label="gateway health" />
            Gateway {catalog.gateway.healthy ? "online" : "offline"}
          </span>
        )}
      </div>

      {/* Catalog / Usage / Live tabs */}
      <div className="flex items-center gap-1 border-b">
        {tabs.map((v) => (
          <button key={v} onClick={() => setView(v)}
            aria-current={view === v ? "page" : undefined}
            className={`px-3 py-2 text-sm font-medium capitalize border-b-2 transition-colors ${
              view === v ? "border-primary text-primary" : "border-transparent text-muted-foreground hover:text-foreground"
            }`}>
            {v}
          </button>
        ))}
      </div>

      {view === "catalog" ? <CatalogView catalog={catalog} error={error} />
        : view === "usage" ? <UsageView />
        : <LiveView />}
    </AppNav>
  );
}

function CatalogView({ catalog, error }: { catalog: ModelsCatalog | null; error: string | null }) {
  return (
    <>
      <p className="text-sm text-muted-foreground max-w-3xl">
        Every container gets these aliases at spin-up — no accounts, no keys to paste.
        Target the alias; the backing model can be upgraded platform-wide without
        touching your code. Raw catalog model names pass through too.
      </p>

      {error && <p className="text-sm text-status-error">{error}</p>}

      {catalog === null && !error ? (
        <p className="text-sm text-muted-foreground">Loading…</p>
      ) : catalog && (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {catalog.aliases.map((a) => (
            <Card key={a.alias}>
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  <StatusDot
                    status={a.available && catalog.gateway.healthy ? "success" : a.available ? "warning" : "neutral"}
                    label={a.available ? "alias health" : "unavailable"}
                  />
                  <span className="font-mono">{a.alias}</span>
                </CardTitle>
                <CardAction>
                  <span className="rounded-full border px-2 py-0.5 text-xs text-muted-foreground">
                    {TIER_LABELS[a.tier] ?? a.tier}
                  </span>
                </CardAction>
              </CardHeader>
              <CardContent className="space-y-2">
                <p className="text-sm text-muted-foreground">{a.description}</p>
                <p className="text-xs font-mono text-muted-foreground">
                  {a.available && a.backing_model
                    ? <>serving <span className="text-foreground">{a.backing_model}</span></>
                    : "requires local provider"}
                </p>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      <Snippets />
    </>
  );
}

type Grouping = "workspace" | "alias" | "owner";

function UsageView() {
  const [usage, setUsage] = useState<ModelsUsage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [group, setGroup] = useState<Grouping>("workspace");  // workspace = default/authoritative

  useEffect(() => {
    getModelsUsage().then(setUsage).catch((e) => setError((e as Error).message));
  }, []);

  if (error) return <p className="text-sm text-status-error">{error}</p>;
  if (usage === null) return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (!usage.available)
    return <p className="text-sm text-muted-foreground">{usage.detail || "Usage is unavailable."}</p>;

  const GROUPS: Array<{ key: Grouping; label: string }> = [
    { key: "workspace", label: "Workspace" },
    { key: "alias", label: "Alias" },
    { key: "owner", label: "Runtime owner" },  // instance-level attribution by design
  ];
  const rows: UsageRow[] =
    group === "workspace" ? usage.by_workspace : group === "alias" ? usage.by_alias : usage.by_owner;
  const firstColLabel = GROUPS.find((g) => g.key === group)!.label;
  const rowKey = (r: UsageRow) =>
    group === "workspace" ? (r.workspace ?? "") : group === "alias" ? (r.alias ?? "") : (r.owner_id ?? "");
  const rowName = (r: UsageRow) =>
    group === "owner" ? (r.owner_name || r.owner_id || "—") : rowKey(r);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-4">
        <StatTile label="Total tokens" value={usage.total_tokens.toLocaleString()} />
        <StatTile label="Requests" value={usage.total_requests.toLocaleString()} />
        <StatTile label="Events scanned" value={usage.event_count.toLocaleString()} />
      </div>

      <div className="flex items-center gap-1">
        {GROUPS.map((g) => (
          <button key={g.key} onClick={() => setGroup(g.key)}
            className={`px-3 py-1.5 text-sm rounded-md transition-colors ${
              group === g.key ? "bg-secondary text-foreground font-medium" : "text-muted-foreground hover:text-foreground"
            }`}>
            {g.label}
          </button>
        ))}
      </div>

      <Card className="py-0 gap-0 overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b text-left text-muted-foreground">
              <th className="px-4 py-2 font-medium">{firstColLabel}</th>
              <th className="px-4 py-2 font-medium text-right">Requests</th>
              <th className="px-4 py-2 font-medium text-right">Prompt</th>
              <th className="px-4 py-2 font-medium text-right">Completion</th>
              <th className="px-4 py-2 font-medium text-right">Total tokens</th>
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 ? (
              <tr><td colSpan={5} className="px-4 py-6 text-center text-muted-foreground">No usage recorded yet.</td></tr>
            ) : rows.map((r) => (
              <tr key={rowKey(r)} className="border-b last:border-0">
                <td className="px-4 py-2 font-mono">{rowName(r)}</td>
                <td className="px-4 py-2 text-right tabular-nums">{r.requests.toLocaleString()}</td>
                <td className="px-4 py-2 text-right tabular-nums text-muted-foreground">{r.prompt_tokens.toLocaleString()}</td>
                <td className="px-4 py-2 text-right tabular-nums text-muted-foreground">{r.completion_tokens.toLocaleString()}</td>
                <td className="px-4 py-2 text-right tabular-nums font-medium">{r.total_tokens.toLocaleString()}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
      <p className="text-xs text-muted-foreground">
        Attribution is Runtime-level by design — a shared Runtime is one owner.
        Workspace rollups are the authoritative layer.
      </p>
    </div>
  );
}

function StatTile({ label, value, tone }: { label: string; value: string; tone?: "error" | "warning" }) {
  const color = tone === "error" ? "text-status-error" : tone === "warning" ? "text-status-warning" : "";
  return (
    <Card className="py-3 gap-0">
      <CardContent className="px-4">
        <div className={`text-2xl font-semibold tabular-nums ${color}`}>{value}</div>
        <div className="text-xs text-muted-foreground">{label}</div>
      </CardContent>
    </Card>
  );
}

// ── Live tab (admin-only): real-time Model-Hub traffic + session logs ──

function timeAgo(ms: number): string {
  const s = Math.max(0, (Date.now() - ms) / 1000);
  if (s < 60) return `${Math.floor(s)}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  return `${Math.floor(s / 3600)}h ago`;
}

const KIND_STATUS: Record<string, "success" | "error" | "warning" | "neutral"> = {
  ok: "success", error: "error", rate_limited: "warning", quota: "warning", info: "neutral",
};

function LiveView() {
  const [summary, setSummary] = useState<ModelsObserveSummary | null>(null);
  const [logs, setLogs] = useState<ModelsLogEntry[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [windowMin, setWindowMin] = useState(15);
  const [paused, setPaused] = useState(false);
  const [filters, setFilters] = useState({ instance_id: "", workspace: "", alias: "", kind: "" });
  const timer = useRef<ReturnType<typeof setInterval> | null>(null);

  useEffect(() => {
    let alive = true;
    const tick = async () => {
      try {
        const [s, l] = await Promise.all([
          getModelsObserveSummary(windowMin),
          getModelsObserveLogs({ ...filters, limit: 200 }),
        ]);
        if (!alive) return;
        setSummary(s);
        setLogs(l.entries || []);
        setError(null);
      } catch (e) {
        if (alive) setError((e as Error).message);
      }
    };
    tick();
    if (!paused) timer.current = setInterval(tick, 2500);
    return () => { alive = false; if (timer.current) clearInterval(timer.current); };
  }, [paused, windowMin, filters]);

  const setFilter = (k: keyof typeof filters, v: string) => setFilters((f) => ({ ...f, [k]: v }));

  if (error && !summary) return <p className="text-sm text-status-error">{error}</p>;
  if (summary && !summary.available)
    return <p className="text-sm text-muted-foreground">{summary.detail || "Live traffic is unavailable."}</p>;

  return (
    <div className="space-y-4">
      {/* live header */}
      <div className="flex flex-wrap items-center gap-3">
        <span className="inline-flex items-center gap-2 text-sm font-medium">
          <StatusDot status={paused ? "neutral" : "success"} pulse={!paused} label="live" />
          {paused ? "Paused" : "Live"}
        </span>
        <select value={windowMin} onChange={(e) => setWindowMin(Number(e.target.value))}
          className="rounded-md border bg-card px-2 py-1 text-sm">
          <option value={5}>last 5 min</option>
          <option value={15}>last 15 min</option>
          <option value={60}>last 60 min</option>
        </select>
        <button onClick={() => setPaused((p) => !p)}
          className="rounded-md border px-2.5 py-1 text-sm hover:bg-secondary">
          {paused ? "Resume" : "Pause"}
        </button>
        {summary && (
          <span className="inline-flex items-center gap-2 text-sm text-muted-foreground">
            <StatusDot status={summary.gateway.healthy ? "success" : "error"} label="gateway" />
            Gateway {summary.gateway.healthy ? "online" : "offline"}
          </span>
        )}
        <span className="ml-auto text-xs text-muted-foreground">
          {summary ? `updated ${timeAgo(summary.as_of_ms)}` : "loading…"}
        </span>
      </div>

      {/* health tiles */}
      {summary && (
        <div className="flex flex-wrap items-center gap-3">
          <StatTile label={`Requests (${summary.window_minutes}m)`} value={summary.requests.toLocaleString()} />
          <StatTile label="Requests / min" value={summary.requests_per_min.toLocaleString()} />
          <StatTile label={`Failed (${(summary.error_rate * 100).toFixed(1)}%)`}
            value={summary.failed.toLocaleString()} tone={summary.failed ? "error" : undefined} />
          <StatTile label="Rate-limited" value={summary.rate_limited.toLocaleString()}
            tone={summary.rate_limited ? "warning" : undefined} />
          <StatTile label="Cache hits" value={summary.cache_hits.toLocaleString()} />
          <StatTile label="p95 latency"
            value={summary.latency_ms.p95 != null ? `${Math.round(summary.latency_ms.p95)} ms` : "—"} />
          {summary.empty_completions > 0 && (
            <StatTile label="Empty completions" value={summary.empty_completions.toLocaleString()} tone="warning" />
          )}
        </div>
      )}

      {/* top errors — the fastest path to "why are AI features failing?" */}
      {summary && summary.top_errors.length > 0 && (
        <Card className="py-4 gap-3">
          <CardContent className="px-4 space-y-1.5">
            <div className="text-xs font-medium text-muted-foreground">Top errors ({summary.window_minutes}m)</div>
            {summary.top_errors.map((e, i) => (
              <div key={i} className="flex items-center gap-2 text-sm">
                <span className="rounded bg-status-error/10 text-status-error px-1.5 py-0.5 text-xs font-mono">
                  {e.status_code || "ERR"} {e.error_class}
                </span>
                <span className="font-mono text-muted-foreground">{e.alias || "—"}
                  {e.resolved_model ? ` → ${e.resolved_model}` : ""}</span>
                {e.detail && <span className="truncate text-muted-foreground">{e.detail}</span>}
                <span className="ml-auto tabular-nums text-muted-foreground">×{e.count}</span>
              </div>
            ))}
          </CardContent>
        </Card>
      )}

      {/* session / request-log filters */}
      <div className="flex flex-wrap items-center gap-2">
        <input value={filters.instance_id} onChange={(e) => setFilter("instance_id", e.target.value)}
          placeholder="filter by Runtime id (session)…"
          className="rounded-md border bg-card px-2 py-1 text-sm font-mono w-64" />
        <input value={filters.workspace} onChange={(e) => setFilter("workspace", e.target.value)}
          placeholder="workspace" className="rounded-md border bg-card px-2 py-1 text-sm w-40" />
        <input value={filters.alias} onChange={(e) => setFilter("alias", e.target.value)}
          placeholder="model (catalyst/code)" className="rounded-md border bg-card px-2 py-1 text-sm font-mono w-48" />
        <select value={filters.kind} onChange={(e) => setFilter("kind", e.target.value)}
          className="rounded-md border bg-card px-2 py-1 text-sm">
          <option value="">all</option>
          <option value="ok">ok</option>
          <option value="error">error</option>
          <option value="rate_limited">rate-limited</option>
        </select>
        {(filters.instance_id || filters.workspace || filters.alias || filters.kind) && (
          <button onClick={() => setFilters({ instance_id: "", workspace: "", alias: "", kind: "" })}
            className="rounded-md border px-2 py-1 text-xs hover:bg-secondary">clear</button>
        )}
      </div>

      {/* live request log */}
      <Card className="py-0 gap-0 overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b text-left text-muted-foreground">
              <th className="px-3 py-2 font-medium">When</th>
              <th className="px-3 py-2 font-medium">Status</th>
              <th className="px-3 py-2 font-medium">Model</th>
              <th className="px-3 py-2 font-medium text-right">Tokens</th>
              <th className="px-3 py-2 font-medium text-right">Latency</th>
              <th className="px-3 py-2 font-medium">Workspace / Runtime</th>
              <th className="px-3 py-2 font-medium">Detail</th>
            </tr>
          </thead>
          <tbody>
            {logs.length === 0 ? (
              <tr><td colSpan={7} className="px-3 py-6 text-center text-muted-foreground">
                No requests in view yet.</td></tr>
            ) : logs.map((r) => (
              <tr key={r.id} className="border-b last:border-0 align-top">
                <td className="px-3 py-1.5 whitespace-nowrap text-muted-foreground">{timeAgo(r.ts_ms)}</td>
                <td className="px-3 py-1.5">
                  <span className="inline-flex items-center gap-1.5">
                    <StatusDot status={KIND_STATUS[r.kind] || "neutral"} label={r.kind} />
                    <span className="tabular-nums">{r.status_code ?? (r.kind === "rate_limited" ? "429" : "")}</span>
                  </span>
                </td>
                <td className="px-3 py-1.5 font-mono">
                  {r.alias || "—"}
                  {r.resolved_model && <span className="text-muted-foreground"> → {r.resolved_model}</span>}
                  {r.cache_hit && <span className="ml-1 rounded bg-secondary px-1 text-xs">cache</span>}
                  {r.empty_completion && <span className="ml-1 rounded bg-status-warning/10 text-status-warning px-1 text-xs">empty</span>}
                </td>
                <td className="px-3 py-1.5 text-right tabular-nums text-muted-foreground">
                  {r.kind === "ok" ? `${r.prompt_tokens}/${r.completion_tokens}` : r.count ? `×${r.count}` : "—"}
                </td>
                <td className="px-3 py-1.5 text-right tabular-nums text-muted-foreground">
                  {r.latency_ms != null ? `${Math.round(r.latency_ms)} ms` : "—"}
                </td>
                <td className="px-3 py-1.5 font-mono text-xs text-muted-foreground">
                  {r.workspace || "—"}{r.instance_id ? ` / ${r.instance_id.slice(0, 10)}` : ""}
                </td>
                <td className="px-3 py-1.5 text-xs">
                  {r.kind === "error"
                    ? <span className="text-status-error">{r.error_class}{r.error_detail ? `: ${r.error_detail}` : ""}
                        {r.retry_after ? ` (retry ${r.retry_after}s)` : ""}</span>
                    : <span className="text-muted-foreground">{r.owner_name || ""}</span>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
      <p className="text-xs text-muted-foreground">
        Metadata only — prompts and responses are never shown unless an operator enables body capture
        {summary?.bodies_captured ? " (currently ON)" : ""}. Attribution is Runtime-level; a session is one Runtime id.
      </p>
    </div>
  );
}

function Snippets() {
  const [tab, setTab] = useState(SNIPPETS[0].key);
  const active = SNIPPETS.find((s) => s.key === tab) ?? SNIPPETS[0];

  return (
    <div className="space-y-2">
      <h2 className="text-lg font-semibold">Use it from your container</h2>
      <Card className="py-0 gap-0 overflow-hidden">
        <div className="flex items-center gap-1 border-b px-2 pt-2 overflow-x-auto">
          {SNIPPETS.map((s) => (
            <button key={s.key} onClick={() => setTab(s.key)}
              className={`px-3 py-1.5 text-sm rounded-t-md whitespace-nowrap transition-colors ${
                tab === s.key
                  ? "bg-secondary text-foreground font-medium"
                  : "text-muted-foreground hover:text-foreground"
              }`}>
              {s.label}
            </button>
          ))}
          <CopyButton text={active.code} />
        </div>
        <pre className="p-4 text-sm font-mono overflow-x-auto whitespace-pre">{active.code}</pre>
      </Card>
    </div>
  );
}

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      /* clipboard unavailable (http, permissions) — leave the button as-is */
    }
  };

  return (
    <button onClick={copy} title="Copy snippet"
      className="ml-auto mb-1 inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs hover:bg-secondary">
      {copied ? <Check className="h-3.5 w-3.5 text-status-success" /> : <Copy className="h-3.5 w-3.5" />}
      {copied ? "Copied" : "Copy"}
    </button>
  );
}
