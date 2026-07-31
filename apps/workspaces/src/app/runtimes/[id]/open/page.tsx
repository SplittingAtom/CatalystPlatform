"use client";

import { use, useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowLeft, Check, ChevronDown, ExternalLink, FileDiff, GitBranch, GitCommit,
  Loader2, RefreshCw, ScrollText, X,
} from "lucide-react";
import { ThemeToggle, useToast } from "@catalyst/ui";
import {
  commitWorkload, getAllWorkloads, wlConnect, wlGit,
  type GitFile, type GitStatus,
} from "@/lib/api";
import { LogViewer } from "@/components/log-viewer";
import { RuntimeTelemetry } from "@/components/runtime-telemetry";
import { toWorkload, type Workload } from "@/lib/workload";

const LOG_DRAWER_DEFAULT_PX = 320;
const LOG_DRAWER_MIN_PX = 140;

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
  const [logsOpen, setLogsOpen] = useState(false);
  const [logHeight, setLogHeight] = useState(LOG_DRAWER_DEFAULT_PX);
  const [dragging, setDragging] = useState(false);
  const dragStart = useRef<{ y: number; height: number } | null>(null);

  // Drag the drawer's top edge to resize; the iframe ignores pointer events
  // while dragging so mousemove keeps reaching us.
  const startDrag = (e: React.MouseEvent) => {
    dragStart.current = { y: e.clientY, height: logHeight };
    setDragging(true);
    const onMove = (ev: MouseEvent) => {
      const start = dragStart.current;
      if (!start) return;
      const max = window.innerHeight - 160;
      setLogHeight(Math.min(max, Math.max(LOG_DRAWER_MIN_PX, start.height + (start.y - ev.clientY))));
    };
    const onUp = () => {
      setDragging(false);
      dragStart.current = null;
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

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

        {/* Live CPU/RAM meters (spec 18a40ef3) — Prometheus-backed, no execs. */}
        <span className="ml-auto flex items-center border-r pr-3 mr-1">
          <RuntimeTelemetry runtimeId={id} />
        </span>

        <div className="flex items-center gap-2">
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
          <button onClick={() => setLogsOpen((v) => !v)} title="Live container logs"
            className={`inline-flex items-center gap-1 p-1 rounded hover:bg-secondary text-xs ${logsOpen ? "text-primary" : ""}`}>
            <ScrollText className="h-3.5 w-3.5" /> Logs
          </button>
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
        <iframe src={url} title={workload?.name ?? "workspace"}
          className={`flex-1 w-full border-0 ${dragging ? "pointer-events-none" : ""}`} />
      ) : (
        <div className="flex-1 grid place-items-center text-sm text-muted-foreground">
          <span className="flex items-center gap-2"><Loader2 className="h-4 w-4 animate-spin" /> Connecting…</span>
        </div>
      )}

      {/* ── live logs drawer (spec 18a40ef3) ── */}
      {logsOpen && (
        <div style={{ height: logHeight }} className="shrink-0 border-t flex flex-col bg-card">
          <div onMouseDown={startDrag} title="Drag to resize"
            className="h-1.5 shrink-0 cursor-row-resize bg-border/60 hover:bg-primary/50" />
          <LogViewer runtimeId={id} className="flex-1" />
        </div>
      )}
    </div>
  );
}
