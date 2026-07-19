"use client";

import { use, useCallback, useEffect, useState } from "react";
import {
  ArrowLeft, Check, ExternalLink, GitBranch, GitCommit, Loader2, RefreshCw,
} from "lucide-react";
import { ThemeToggle, useToast } from "@catalyst/ui";
import { commitInstance, getAllInstances, giConnect, giGit, type GitStatus, type Instance } from "@/lib/api";

/** Full-screen wrapper: git-status bar on top, the instance's own web UI in
 * an iframe below. The bar polls compute for branch/dirty/ahead and offers
 * commit & push with a message — users can't work without seeing whether
 * they owe a commit. */
export default function InstanceOpenPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const toast = useToast();
  const [instance, setInstance] = useState<Instance | null>(null);
  const [url, setUrl] = useState<string | null>(null);
  const [git, setGit] = useState<GitStatus | null>(null);
  const [gitErr, setGitErr] = useState<string | null>(null);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    getAllInstances()
      .then((all) => setInstance(all.find((i) => i.id === id) ?? null))
      .catch((e) => toast.error((e as Error).message));
    giConnect(id).then((r) => setUrl(r.url)).catch((e) => toast.error((e as Error).message));
  }, [id, toast]);

  const pollGit = useCallback(() => {
    giGit(id)
      .then((g) => { setGit(g); setGitErr(null); })
      .catch((e) => setGitErr((e as Error).message));
  }, [id]);
  useEffect(() => {
    pollGit();
    const t = setInterval(pollGit, 20000);
    return () => clearInterval(t);
  }, [pollGit]);

  const commit = async () => {
    setBusy(true);
    try {
      const r = await commitInstance(id, message.trim() || "checkpoint from Catalyst Workspaces");
      if (r.committed) { toast.success(`Pushed ${r.commit_sha}`); setMessage(""); }
      else toast.toast("Nothing to commit — working tree clean");
      pollGit();
    } catch (e) { toast.error((e as Error).message); }
    finally { setBusy(false); }
  };

  // Badge: green up-to-date / amber uncommitted / blue unpushed.
  const badge = !git ? null
    : git.dirty > 0
      ? { cls: "border-amber-500/50 bg-amber-500/10 text-amber-500", label: `${git.dirty} uncommitted` }
      : git.ahead > 0
        ? { cls: "border-sky-500/50 bg-sky-500/10 text-sky-500", label: `${git.ahead} to push` }
        : { cls: "border-status-success/50 bg-status-success/10 text-status-success", label: "Up to date" };

  return (
    <div className="h-screen flex flex-col bg-background text-foreground">
      {/* ── git bar ── */}
      <div className="flex items-center gap-3 border-b bg-card px-3 py-1.5 text-sm shrink-0">
        <a href="/instances" title="Back to Instances"
          className="p-1 rounded hover:bg-secondary"><ArrowLeft className="h-4 w-4" /></a>
        <span className="font-medium truncate max-w-48">{instance?.name ?? "…"}</span>

        {git && (
          <>
            <span className="flex items-center gap-1 text-xs text-muted-foreground">
              <GitBranch className="h-3.5 w-3.5" /> {git.branch}
            </span>
            {badge && (
              <span className={`flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs ${badge.cls}`}>
                {git.dirty === 0 && git.ahead === 0 && <Check className="h-3 w-3" />}
                {badge.label}
              </span>
            )}
            <span className="hidden lg:inline text-xs text-muted-foreground truncate max-w-72"
              title={`${git.last_sha} ${git.last_message}`}>
              {git.last_sha} · {git.last_message} · {git.last_when}
            </span>
          </>
        )}
        {gitErr && <span className="text-xs text-muted-foreground">git: {gitErr}</span>}

        <div className="ml-auto flex items-center gap-2">
          <input
            value={message}
            onChange={(e) => setMessage(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && !busy && commit()}
            placeholder="Commit message…"
            className="w-56 rounded-md border bg-background px-2 py-1 text-xs"
          />
          <button onClick={commit} disabled={busy || (git !== null && git.dirty === 0 && git.ahead === 0)}
            className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-2.5 py-1 text-xs font-medium hover:opacity-90 disabled:opacity-50">
            {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <GitCommit className="h-3.5 w-3.5" />}
            Commit &amp; push
          </button>
          <button onClick={pollGit} title="Refresh git status"
            className="p-1 rounded hover:bg-secondary"><RefreshCw className="h-3.5 w-3.5" /></button>
          {url && (
            <a href={url} target="_blank" rel="noreferrer" title="Open in its own tab"
              className="p-1 rounded hover:bg-secondary"><ExternalLink className="h-3.5 w-3.5" /></a>
          )}
          <ThemeToggle />
        </div>
      </div>

      {/* ── embedded runtime UI ── */}
      {url ? (
        <iframe src={url} title={instance?.name ?? "workspace"} className="flex-1 w-full border-0" />
      ) : (
        <div className="flex-1 grid place-items-center text-sm text-muted-foreground">
          <span className="flex items-center gap-2"><Loader2 className="h-4 w-4 animate-spin" /> Connecting…</span>
        </div>
      )}
    </div>
  );
}
