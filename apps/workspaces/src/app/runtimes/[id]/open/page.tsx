"use client";

import { use, useCallback, useEffect, useState } from "react";
import {
  ArrowLeft, Check, ChevronDown, ExternalLink, FileDiff, GitBranch, GitCommit,
  Loader2, RefreshCw, X,
} from "lucide-react";
import { ThemeToggle, useToast } from "@catalyst/ui";
import {
  commitWorkload, getAllWorkloads, wlConnect, wlGit,
  type GitFile, type GitStatus,
} from "@/lib/api";
import { toWorkload, type Workload } from "@/lib/workload";

/** Map porcelain status codes to a label + color. */
function fileState(code: string): { label: string; cls: string } {
  if (code.includes("?")) return { label: "new", cls: "text-status-success" };
  if (code.includes("D")) return { label: "deleted", cls: "text-status-error" };
  if (code.includes("R")) return { label: "renamed", cls: "text-sky-400" };
  return { label: "modified", cls: "text-amber-500" };
}

/** Full-screen wrapper: git-status bar on top, the workload's own web UI in
 * an iframe below. The bar polls compute for branch/dirty/ahead and offers
 * commit & push with a message — users can't work without seeing whether
 * they owe a commit. */
export default function WorkloadOpenPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const toast = useToast();
  const [workload, setWorkload] = useState<Workload | null>(null);
  const [url, setUrl] = useState<string | null>(null);
  const [git, setGit] = useState<GitStatus | null>(null);
  const [gitErr, setGitErr] = useState<string | null>(null);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [filesOpen, setFilesOpen] = useState(false);
  const [files, setFiles] = useState<GitFile[] | null>(null);

  const toggleFiles = async () => {
    const next = !filesOpen;
    setFilesOpen(next);
    if (next) {
      setFiles(null);
      try { setFiles((await wlGit(id, true)).files ?? []); }
      catch (e) { toast.error((e as Error).message); setFilesOpen(false); }
    }
  };

  useEffect(() => {
    getAllWorkloads()
      .then((all) => { const hit = all.find((i) => i.id === id); setWorkload(hit ? toWorkload(hit) : null); })
      .catch((e) => toast.error((e as Error).message));
    wlConnect(id).then((r) => setUrl(r.url)).catch((e) => toast.error((e as Error).message));
  }, [id, toast]);

  const pollGit = useCallback(() => {
    wlGit(id)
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
      const r = await commitWorkload(id, message.trim() || "checkpoint from Catalyst Foundry");
      if (r.committed) { toast.success(`Pushed ${r.commit_sha}`); setMessage(""); setFilesOpen(false); }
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
        <a href="/runtimes" title="Back to Runtimes"
          className="p-1 rounded hover:bg-secondary"><ArrowLeft className="h-4 w-4" /></a>
        <span className="font-medium truncate max-w-48">{workload?.name ?? "…"}</span>

        {git && (
          <>
            <span className="flex items-center gap-1 text-xs text-muted-foreground">
              <GitBranch className="h-3.5 w-3.5" /> {git.branch}
            </span>
            {badge && (
              <button
                onClick={git.dirty > 0 ? toggleFiles : undefined}
                title={git.dirty > 0 ? "Show changed files" : undefined}
                className={`flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs ${badge.cls} ${git.dirty > 0 ? "cursor-pointer hover:opacity-80" : "cursor-default"}`}>
                {git.dirty === 0 && git.ahead === 0 && <Check className="h-3 w-3" />}
                {badge.label}
                {git.dirty > 0 && <ChevronDown className={`h-3 w-3 transition-transform ${filesOpen ? "rotate-180" : ""}`} />}
              </button>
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

      {/* ── changed-files panel (badge click) ── */}
      {filesOpen && (
        <div className="border-b bg-card px-4 py-2 text-sm shrink-0 max-h-56 overflow-auto">
          <div className="flex items-center gap-2 mb-1">
            <FileDiff className="h-4 w-4 text-amber-500" />
            <span className="font-medium text-xs uppercase tracking-wide text-muted-foreground">
              Uncommitted changes{files ? ` (${files.length})` : ""}
            </span>
            <button onClick={() => setFilesOpen(false)}
              className="ml-auto p-1 rounded hover:bg-secondary"><X className="h-3.5 w-3.5" /></button>
          </div>
          {files === null ? (
            <p className="text-xs text-muted-foreground flex items-center gap-2">
              <Loader2 className="h-3.5 w-3.5 animate-spin" /> Reading working tree…
            </p>
          ) : files.length === 0 ? (
            <p className="text-xs text-muted-foreground">Working tree is clean.</p>
          ) : (
            <ul className="font-mono text-xs space-y-0.5">
              {files.map((f) => {
                const st = fileState(f.status);
                return (
                  <li key={f.path} className="flex items-center gap-2">
                    <span className={`w-16 shrink-0 ${st.cls}`}>{st.label}</span>
                    <span className="truncate">{f.path}</span>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      )}

      {/* ── embedded runtime UI ── */}
      {url ? (
        <iframe src={url} title={workload?.name ?? "workspace"} className="flex-1 w-full border-0" />
      ) : (
        <div className="flex-1 grid place-items-center text-sm text-muted-foreground">
          <span className="flex items-center gap-2"><Loader2 className="h-4 w-4 animate-spin" /> Connecting…</span>
        </div>
      )}
    </div>
  );
}
