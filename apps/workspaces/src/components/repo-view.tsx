"use client";

import { useEffect, useState } from "react";
import { FileCode, GitCommit } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@catalyst/ui";
import { getCommits, getReadme } from "@/lib/api";
import { ApiError } from "@/lib/session";
import { renderMarkdown } from "@/lib/markdown";

function decodeBase64(s: string): string {
  try { return typeof atob !== "undefined" ? atob(s) : Buffer.from(s, "base64").toString("utf8"); }
  catch { return ""; }
}

export function RepoView({ owner, repo, onError }:
  { owner: string; repo: string; onError: (m: string) => void }) {
  const [readme, setReadme] = useState<string | null>(null);
  const [commits, setCommits] = useState<Array<{ sha: string; commit: { message: string } }> | null>(null);

  useEffect(() => {
    getReadme(owner, repo).then((r) => setReadme(decodeBase64(r.content || "")))
      .catch(() => setReadme(null));
    getCommits(owner, repo).then(setCommits)
      .catch((e) => {
        // Uninitialized repo (404): no commits yet — empty state, not error.
        if (e instanceof ApiError && e.status === 404) setCommits([]);
        else onError((e as Error).message);
      });
  }, [owner, repo, onError]);

  return (
    <Card>
      <CardHeader>
        <CardTitle as="h2" className="flex items-center gap-2 text-lg">
          <FileCode className="h-5 w-5 text-primary" /> {owner}/{repo}
        </CardTitle>
      </CardHeader>
      <CardContent>
        <div className="grid md:grid-cols-2 gap-6">
          <div>
            <h3 className="text-xs uppercase tracking-wide text-muted-foreground mb-2">Recent commits</h3>
            {commits === null ? <p className="text-sm text-muted-foreground">Loading…</p>
              : commits.length === 0 ? <p className="text-sm text-muted-foreground">No commits yet.</p> : (
              <ul className="text-sm space-y-1 max-h-48 overflow-auto">
                {commits.slice(0, 10).map((c) => (
                  <li key={c.sha} className="flex items-start gap-2">
                    <GitCommit className="h-3.5 w-3.5 mt-0.5 text-muted-foreground shrink-0" />
                    <span className="truncate">{c.commit.message.split("\n")[0]}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
          <div>
            <h3 className="text-xs uppercase tracking-wide text-muted-foreground mb-2">README</h3>
            {readme ? (
              <div className="prose-sm max-w-none text-sm max-h-96 overflow-auto [&_h1]:text-lg [&_h1]:font-semibold [&_h1]:mb-2 [&_h2]:text-base [&_h2]:font-semibold [&_h2]:mt-3 [&_h2]:mb-1 [&_code]:bg-secondary [&_code]:px-1 [&_code]:rounded [&_ul]:list-disc [&_ul]:pl-5 [&_a]:text-primary"
                dangerouslySetInnerHTML={{ __html: renderMarkdown(readme) }} />
            ) : <p className="text-sm text-muted-foreground">No README.</p>}
          </div>
        </div>
      </CardContent>
    </Card>
  );
}
