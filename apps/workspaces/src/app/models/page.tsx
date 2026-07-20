"use client";

import { useEffect, useState } from "react";
import { BrainCircuit, Check, Copy } from "lucide-react";
import { StatusDot } from "@catalyst/ui";
import { AppNav } from "@/components/app-nav";
import { getModelsCatalog, type ModelsCatalog } from "@/lib/api";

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
  const [catalog, setCatalog] = useState<ModelsCatalog | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getModelsCatalog().then(setCatalog).catch((e) => setError((e as Error).message));
  }, []);

  return (
    <AppNav active="models">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold flex items-center gap-2">
          <BrainCircuit className="h-6 w-6 text-primary" /> Models
        </h1>
        {catalog && (
          <span className="inline-flex items-center gap-2 text-sm text-muted-foreground">
            <StatusDot status={catalog.gateway.healthy ? "success" : "error"}
              pulse={catalog.gateway.healthy} label="gateway health" />
            Gateway {catalog.gateway.healthy ? "online" : "offline"}
          </span>
        )}
      </div>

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
            <div key={a.alias} className="glow-hover rounded-lg border bg-card p-4 space-y-2">
              <div className="flex items-center gap-2">
                <StatusDot
                  status={a.available && catalog.gateway.healthy ? "success" : a.available ? "warning" : "neutral"}
                  label={a.available ? "alias health" : "unavailable"}
                />
                <span className="font-mono font-medium">{a.alias}</span>
                <span className="ml-auto rounded-full border px-2 py-0.5 text-xs text-muted-foreground">
                  {TIER_LABELS[a.tier] ?? a.tier}
                </span>
              </div>
              <p className="text-sm text-muted-foreground">{a.description}</p>
              <p className="text-xs font-mono text-muted-foreground">
                {a.available && a.backing_model
                  ? <>serving <span className="text-foreground">{a.backing_model}</span></>
                  : "requires local provider"}
              </p>
            </div>
          ))}
        </div>
      )}

      <Snippets />
    </AppNav>
  );
}

function Snippets() {
  const [tab, setTab] = useState(SNIPPETS[0].key);
  const active = SNIPPETS.find((s) => s.key === tab) ?? SNIPPETS[0];

  return (
    <div className="space-y-2">
      <h2 className="text-lg font-semibold">Use it from your container</h2>
      <div className="rounded-lg border bg-card">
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
      </div>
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
