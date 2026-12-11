"use client";

import { useMemo, useState } from "react";
import { Code2 } from "lucide-react";
import { Card, CardAction, CardContent, CardHeader, CardTitle } from "@catalyst/ui";
import type { ServingVersion } from "@/lib/api";
import {
  curlSnippet, exampleRecord, jsSnippet, pythonSnippet,
  servingClusterBase, servingExternalBase,
} from "@/lib/serving";
import { CopyButton } from "@/components/serving/copy-button";

/**
 * Generated sample code — curl / Python requests / JS fetch — built from the
 * signature and the endpoint URL, with an `<API_KEY>` placeholder. The
 * External / In-cluster toggle swaps the base URL (in-cluster resolves only
 * from workloads running inside the cluster).
 */
export function SampleCode({ owner, repo, slug, version }: {
  owner: string;
  repo: string;
  slug: string;
  version: ServingVersion | null;
}) {
  const [target, setTarget] = useState<"external" | "cluster">("external");
  const base = target === "external"
    ? servingExternalBase(owner, repo, slug)
    : servingClusterBase(owner, repo, slug);

  const record = useMemo(() => exampleRecord(version?.signature), [version]);

  const inCluster = target !== "external";
  const snippets = useMemo(() => ([
    { key: "curl", label: "curl", code: curlSnippet(base, record, undefined, inCluster) },
    { key: "python", label: "Python (requests)", code: pythonSnippet(base, record, inCluster) },
    { key: "js", label: "JS (fetch)", code: jsSnippet(base, record, inCluster) },
  ]), [base, record, inCluster]);

  const [tab, setTab] = useState("curl");
  const active = snippets.find((s) => s.key === tab) ?? snippets[0];

  return (
    <Card>
      <CardHeader>
        <CardTitle as="h2" className="flex items-center gap-2">
          <Code2 className="h-4 w-4 text-primary" /> Sample code
        </CardTitle>
        <CardAction>
          <div className="flex items-center rounded-md border overflow-hidden text-xs">
            <button onClick={() => setTarget("external")} aria-pressed={target === "external"}
              className={`px-2.5 py-1 ${target === "external" ? "bg-secondary font-medium" : "text-muted-foreground hover:text-foreground"}`}>
              External
            </button>
            <button onClick={() => setTarget("cluster")} aria-pressed={target === "cluster"}
              title="Resolves from workloads running inside the cluster"
              className={`px-2.5 py-1 border-l ${target === "cluster" ? "bg-secondary font-medium" : "text-muted-foreground hover:text-foreground"}`}>
              In-cluster
            </button>
          </div>
        </CardAction>
      </CardHeader>
      <CardContent className="space-y-2">
        {target === "cluster" && (
          <p className="text-xs text-muted-foreground">
            The in-cluster URL only resolves from workloads running inside cluster
            (Development, Application, and Agent Workloads).
          </p>
        )}
        <div className="rounded-lg border bg-background/60">
          <div className="flex items-center gap-1 border-b px-2 pt-2 overflow-x-auto">
            {snippets.map((s) => (
              <button key={s.key} onClick={() => setTab(s.key)}
                className={`px-3 py-1.5 text-sm rounded-t-md whitespace-nowrap transition-colors ${
                  tab === s.key
                    ? "bg-secondary text-foreground font-medium"
                    : "text-muted-foreground hover:text-foreground"
                }`}>
                {s.label}
              </button>
            ))}
            <span className="ml-auto mb-1"><CopyButton text={active.code} /></span>
          </div>
          <pre className="p-4 text-sm font-mono overflow-x-auto whitespace-pre">{active.code}</pre>
        </div>
        <p className="text-xs text-muted-foreground">
          Replace <code>&lt;API_KEY&gt;</code> with a key from the Keys section below.
        </p>
      </CardContent>
    </Card>
  );
}
