"use client";

import { useMemo, useState } from "react";
import { FlaskConical, Loader2, Play } from "lucide-react";
import {
  Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle,
} from "@catalyst/ui";
import {
  servingTestInfer, type ServingInferResult, type ServingVersion,
} from "@/lib/api";
import {
  exampleRecord, isBooleanType, isNumericType, servingExternalBase,
} from "@/lib/serving";
import { CopyButton } from "@/components/serving/copy-button";

interface RunResult extends ServingInferResult {
  /** Client-measured wall clock, ms. */
  latencyMs: number;
}

/**
 * Keyless test console (works in both auth modes): a form generated from the
 * active version's signature, or a Raw JSON tab, POSTed to the /serving-test
 * proxy. Shows predictions + request_id + model_version + measured latency,
 * and can emit the REAL external call as curl (with a key placeholder).
 */
export function TestConsole({ owner, repo, slug, version }: {
  owner: string;
  repo: string;
  slug: string;
  /** Signature source — the active (or newest valid) version. */
  version: ServingVersion | null;
}) {
  const inputs = useMemo(() => version?.signature?.inputs ?? [], [version]);
  const example = useMemo(() => exampleRecord(version?.signature), [version]);

  const [mode, setMode] = useState<"form" | "raw">(inputs.length > 0 ? "form" : "raw");
  const [values, setValues] = useState<Record<string, string | boolean>>({});
  const [raw, setRaw] = useState(() => JSON.stringify([example], null, 2));
  const [proba, setProba] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<RunResult | null>(null);

  const fieldValue = (name: string, type: string): string | boolean =>
    values[name] ?? (isBooleanType(type) ? false : "");

  const buildRecords = (): unknown[] => {
    if (mode === "raw") {
      const parsed = JSON.parse(raw);
      if (!Array.isArray(parsed)) throw new Error("The body must be a JSON array of records.");
      return parsed;
    }
    const record: Record<string, unknown> = {};
    for (const [i, f] of inputs.entries()) {
      const key = f.name ?? `f${i}`;
      const v = fieldValue(key, f.type);
      record[key] = isBooleanType(f.type) ? Boolean(v)
        : isNumericType(f.type) ? Number(v === "" ? 0 : v)
        : v;
    }
    return [record];
  };

  const run = async () => {
    setBusy(true); setError(null); setResult(null);
    try {
      const records = buildRecords();
      const t0 = performance.now();
      const r = await servingTestInfer(owner, repo, slug, records, proba);
      setResult({ ...r, latencyMs: Math.round(performance.now() - t0) });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const curlForPayload = (): string => {
    let records: unknown[];
    try { records = buildRecords(); } catch { records = [example]; }
    const base = servingExternalBase(owner, repo, slug);
    return `curl -s -X POST "${base}/infer${proba ? "?proba=true" : ""}" \\
  -H "X-API-Key: <YOUR_API_KEY>" \\
  -H "Content-Type: application/json" \\
  -d '${JSON.stringify(records)}'`;
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle as="h2" className="flex items-center gap-2">
          <FlaskConical className="h-4 w-4 text-primary" /> Test console
        </CardTitle>
        <CardDescription>keyless · via the portal proxy</CardDescription>
        <CardAction>
          <div className="flex items-center gap-2">
            <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
              <input type="checkbox" checked={proba} onChange={(e) => setProba(e.target.checked)} />
              proba (class probabilities)
            </label>
            <CopyButton text={curlForPayload()} label="Copy as curl"
              title="The real external call — swap in your API key" />
          </div>
        </CardAction>
      </CardHeader>
      <CardContent className="space-y-3">
        {version == null ? (
          <p className="text-sm text-muted-foreground">
            No valid version yet — the console needs a signature to build the form.
          </p>
        ) : (
          <>
            <div className="flex items-center gap-1 border-b">
              {(["form", "raw"] as const).map((m) => (
                <button key={m} onClick={() => setMode(m)}
                  className={`px-3 py-1.5 text-sm border-b-2 -mb-px transition ${
                    mode === m ? "border-primary text-foreground font-medium"
                      : "border-transparent text-muted-foreground hover:text-foreground"}`}>
                  {m === "form" ? "Form" : "Raw JSON"}
                </button>
              ))}
            </div>

            {mode === "form" ? (
              inputs.length === 0 ? (
                <p className="text-sm text-muted-foreground">
                  The signature declares no named inputs — use the Raw JSON tab.
                </p>
              ) : (
                <div className="flex flex-wrap gap-3">
                  {inputs.map((f, i) => {
                    const key = f.name ?? `f${i}`;
                    return (
                      <label key={key} className="block text-sm">
                        <span className="block text-muted-foreground mb-1 font-mono text-xs">
                          {key} <span className="opacity-70">({f.type})</span>
                        </span>
                        {isBooleanType(f.type) ? (
                          <input type="checkbox" checked={Boolean(fieldValue(key, f.type))}
                            onChange={(e) => setValues((v) => ({ ...v, [key]: e.target.checked }))}
                            className="h-4 w-4 mt-1.5" />
                        ) : (
                          <input type={isNumericType(f.type) ? "number" : "text"}
                            value={String(fieldValue(key, f.type))} step="any" spellCheck={false}
                            onChange={(e) => setValues((v) => ({ ...v, [key]: e.target.value }))}
                            className="rounded-md border bg-background px-2 py-1 text-sm w-36 font-mono" />
                        )}
                      </label>
                    );
                  })}
                </div>
              )
            ) : (
              <textarea value={raw} onChange={(e) => setRaw(e.target.value)} rows={6} spellCheck={false}
                className="w-full rounded-md border bg-background px-2 py-1.5 text-xs font-mono" />
            )}

            <button onClick={run} disabled={busy}
              className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90 disabled:opacity-50">
              {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
              {busy ? "Running…" : "Run inference"}
            </button>

            {error && (
              <div className="rounded-md border border-status-error/40 bg-status-error/5 px-3 py-2 text-sm text-status-error whitespace-pre-wrap">
                {error}
              </div>
            )}

            {result && (
              <div className="rounded-md border bg-background/60 p-3 space-y-2 text-sm">
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
                  <span>model_version <span className="text-foreground font-mono">{result.model_version}</span></span>
                  <span>request_id <span className="text-foreground font-mono">{result.request_id}</span></span>
                  <span>latency <span className="text-foreground font-mono">{result.latencyMs} ms</span></span>
                </div>
                <pre className="text-xs font-mono overflow-x-auto whitespace-pre-wrap">
                  {JSON.stringify(result.predictions, null, 2)}
                </pre>
              </div>
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}
