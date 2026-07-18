"use client";

import { useEffect, useState } from "react";
import { FileCode, GitCommit, FileText } from "lucide-react";
import { getCommits, getReadme, getTree, type TreeEntry } from "@/lib/api";

function decodeBase64(s: string): string {
  try { return typeof atob !== "undefined" ? atob(s) : Buffer.from(s, "base64").toString("utf8"); }
  catch { return ""; }
}

export function RepoView({ owner, repo, onError }:
  { owner: string; repo: string; onError: (m: string) => void }) {
  const [tree, setTree] = useState<TreeEntry[] | null>(null);
  const [readme, setReadme] = useState<string | null>(null);
  const [commits, setCommits] = useState<Array<{ sha: string; commit: { message: string } }> | null>(null);

  useEffect(() => {
    getTree(owner, repo).then((t) => setTree(t.tree)).catch((e) => onError((e as Error).message));
    getReadme(owner, repo).then((r) => setReadme(decodeBase64(r.content || "")))
      .catch(() => setReadme(null));
    getCommits(owner, repo).then(setCommits).catch((e) => onError((e as Error).message));
  }, [owner, repo, onError]);

  return (
    <div className="rounded-lg border bg-card p-4">
      <h2 className="text-lg font-semibold mb-3 flex items-center gap-2">
        <FileCode className="h-5 w-5 text-primary" /> {owner}/{repo}
      </h2>
      <div className="grid md:grid-cols-2 gap-6">
        <div>
          <h3 className="text-xs uppercase tracking-wide text-muted-foreground mb-2">Files</h3>
          {tree === null ? <p className="text-sm text-muted-foreground">Loading…</p> : (
            <ul className="text-sm font-mono space-y-1 max-h-64 overflow-auto">
              {tree.filter((e) => e.type === "blob").map((e) => (
                <li key={e.path} className="flex items-center gap-2">
                  <FileText className="h-3.5 w-3.5 text-muted-foreground" /> {e.path}
                </li>
              ))}
            </ul>
          )}
          <h3 className="text-xs uppercase tracking-wide text-muted-foreground mt-4 mb-2">Recent commits</h3>
          {commits === null ? <p className="text-sm text-muted-foreground">Loading…</p> : (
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
            <pre className="text-sm whitespace-pre-wrap max-h-96 overflow-auto">{readme}</pre>
          ) : <p className="text-sm text-muted-foreground">No README.</p>}
        </div>
      </div>
    </div>
  );
}
