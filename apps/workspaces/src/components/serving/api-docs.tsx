"use client";

import { BookOpen, ExternalLink } from "lucide-react";
import { Card, CardAction, CardContent, CardHeader, CardTitle } from "@catalyst/ui";
import type { Deployment, ServingVersion } from "@/lib/api";
import { servingExternalBase } from "@/lib/serving";

/**
 * API reference rendered from the version's signature. The live `/docs`
 * (OpenAPI) page cannot be fetched from the browser without a key, so this
 * section IS the schema — and links out to /docs for callers who have one.
 */
export function ApiDocs({ owner, repo, slug, version, deployment }: {
  owner: string;
  repo: string;
  slug: string;
  version: ServingVersion | null;
  deployment: Deployment | null;
}) {
  const base = servingExternalBase(owner, repo, slug);
  const inputs = version?.signature?.inputs ?? [];
  const outputs = version?.signature?.outputs ?? [];

  return (
    <Card>
      <CardHeader>
        <CardTitle as="h2" className="flex items-center gap-2">
          <BookOpen className="h-4 w-4 text-primary" /> API reference
        </CardTitle>
        <CardAction>
          <a href={`${base}/docs`} target="_blank" rel="noreferrer"
            className="inline-flex items-center gap-1 text-xs text-primary hover:underline"
            title="Interactive OpenAPI docs — requires an API key to try calls">
            Live OpenAPI docs <ExternalLink className="h-3 w-3" />
          </a>
        </CardAction>
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        <div className="rounded-md border bg-background/60 p-3 space-y-1 font-mono text-xs overflow-x-auto">
          <p><span className="text-primary font-semibold">POST</span> {base}/infer</p>
          <p className="text-muted-foreground">GET {base}/health · GET {base}/docs</p>
        </div>

        <div>
          <p className="font-medium mb-1">Request body — a JSON array of records</p>
          {inputs.length === 0 ? (
            <p className="text-xs text-muted-foreground">
              No valid version yet — the input schema appears once a version passes validation.
            </p>
          ) : (
            <div className="overflow-x-auto rounded-md border">
              <table className="w-full text-xs">
                <thead>
                  <tr className="border-b bg-background/60 text-left text-muted-foreground">
                    <th className="px-3 py-1.5 font-medium">Field</th>
                    <th className="px-3 py-1.5 font-medium">Type</th>
                  </tr>
                </thead>
                <tbody>
                  {inputs.map((f, i) => (
                    <tr key={f.name ?? i} className="border-b last:border-0">
                      <td className="px-3 py-1.5 font-mono">{f.name ?? `f${i}`}</td>
                      <td className="px-3 py-1.5 font-mono text-muted-foreground">{f.type}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div>
          <p className="font-medium mb-1">Response</p>
          <pre className="rounded-md border bg-background/60 p-3 text-xs font-mono overflow-x-auto">
  {`{
    "predictions": [...],   // one entry per input record${outputs.length > 0 ? `  (${outputs.map((o) => o.type).join(", ")})` : ""}
    "model_version": ${version ? version.version : 1},
    "request_id": "…"
  }`}
          </pre>
          <p className="text-xs text-muted-foreground mt-1">
            Add <code>?proba=true</code> for class probabilities (classifiers only).
          </p>
        </div>

        <div>
          <p className="font-medium mb-1">Authentication</p>
          <p className="text-xs text-muted-foreground">
            {deployment?.auth_mode === "public"
              ? "This endpoint is public — no header required. Switch back to API-key mode in the Keys section."
              : <>Send an <code className="font-mono">X-API-Key</code> header with a key minted in the Keys section.</>}
          </p>
        </div>
      </CardContent>
    </Card>
  );
}
