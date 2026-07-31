"use client";

import { memo, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowDownToLine, Clock, Copy, Download, Eraser, History, Loader2, Search,
  WrapText,
} from "lucide-react";
import { parseAnsiSpans, useToast, type LogLevel } from "@catalyst/ui";
import { getRuntimeHealth } from "@/lib/api";
import { useLogStream, type LogEntry } from "@/lib/use-log-stream";

const TAIL_CHOICES = [100, 300, 1000] as const;
/** Considered "at the bottom" (still following) within this many px. */
const FOLLOW_SLACK_PX = 40;

const LEVEL_ROW: Record<LogLevel, string> = {
  error: "border-l-2 border-status-error/70 bg-status-error/5",
  warn: "border-l-2 border-amber-500/70 bg-amber-500/5",
  info: "border-l-2 border-transparent",
  debug: "border-l-2 border-transparent opacity-70",
};

const DIVIDER_LABEL: Record<string, string> = {
  stream_closed: "log stream ended — container stopped or restarted",
  no_pod: "no pod running — waiting for the container",
  error: "log stream error — reconnecting",
};

/** One rendered line. Memoized: old entries keep their object identity, so a
 * flood of appends re-renders only the new rows. */
const LogRow = memo(function LogRow({ entry, wrap, showTs }:
  { entry: LogEntry; wrap: boolean; showTs: boolean }) {
  if (entry.divider) {
    return (
      <div className="flex items-center gap-2 px-3 py-1 text-[11px] text-muted-foreground select-none"
        style={{ contentVisibility: "auto" }}>
        <span className="h-px flex-1 bg-border" />
        {DIVIDER_LABEL[entry.divider] ?? entry.divider}
        <span className="h-px flex-1 bg-border" />
      </div>
    );
  }
  const spans = entry.raw.includes("\x1b") ? parseAnsiSpans(entry.raw) : null;
  return (
    <div
      className={`px-2 font-mono text-xs leading-5 ${LEVEL_ROW[entry.level ?? "info"]} ${wrap ? "whitespace-pre-wrap break-all" : "whitespace-pre"}`}
      style={{ contentVisibility: "auto", containIntrinsicSize: "auto 20px" }}>
      {showTs && entry.ts && (
        <span className="text-muted-foreground mr-2 select-none">
          {entry.ts.slice(11, 23) || entry.ts}
        </span>
      )}
      {spans
        ? spans.map((s, i) => (
            <span key={i} style={{
              color: s.color,
              backgroundColor: s.background,
              fontWeight: s.bold ? 600 : undefined,
              opacity: s.dim ? 0.6 : undefined,
              fontStyle: s.italic ? "italic" : undefined,
              textDecoration: s.underline ? "underline" : undefined,
            }}>{s.text}</span>
          ))
        : entry.raw || " "}
    </div>
  );
});

/**
 * Rich streaming log viewer (spec 18a40ef3): live follow with pause-on-scroll
 * and a jump-to-live pill, text filter, level highlighting, ANSI colors,
 * timestamps/wrap toggles, tail selection, pre-crash view, copy/download, and
 * a bounded buffer. Fed by the follow-mode SSE stream — no polling.
 */
export function LogViewer({ runtimeId, className }: { runtimeId: string; className?: string }) {
  const toast = useToast();
  const [filter, setFilter] = useState("");
  const [tail, setTail] = useState<number>(300);
  const [timestamps, setTimestamps] = useState(false);
  const [wrap, setWrap] = useState(true);
  const [mode, setMode] = useState<"live" | "previous">("live");
  const [previous, setPrevious] = useState<string | null>(null);
  const [following, setFollowing] = useState(true);
  const [newCount, setNewCount] = useState(0);

  const { entries, trimmed, error, clear } = useLogStream(runtimeId, {
    tail, timestamps, enabled: mode === "live",
  });

  const scrollRef = useRef<HTMLDivElement>(null);
  const followingRef = useRef(true);
  followingRef.current = following;

  // Follow: stick to the bottom on new entries unless the user scrolled up.
  const lastSeq = entries.length ? entries[entries.length - 1].seq : -1;
  const seenSeqRef = useRef(-1);
  useEffect(() => {
    const el = scrollRef.current;
    if (!el || lastSeq === seenSeqRef.current) return;
    const added = lastSeq - seenSeqRef.current;
    seenSeqRef.current = lastSeq;
    if (followingRef.current) el.scrollTop = el.scrollHeight;
    else setNewCount((c) => c + added);
  }, [lastSeq]);

  const onScroll = () => {
    const el = scrollRef.current;
    if (!el) return;
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < FOLLOW_SLACK_PX;
    if (atBottom !== followingRef.current) {
      setFollowing(atBottom);
      if (atBottom) setNewCount(0);
    }
  };

  const jumpToLive = () => {
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
    setFollowing(true);
    setNewCount(0);
  };

  const q = filter.trim().toLowerCase();
  const visible = useMemo(
    () => (q ? entries.filter((e) => e.divider || e.plain.toLowerCase().includes(q)) : entries),
    [entries, q],
  );

  const bufferText = () =>
    visible.filter((e) => !e.divider)
      .map((e) => (e.ts ? `${e.ts} ${e.plain}` : e.plain)).join("\n");

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(bufferText());
      toast.success("Copied log buffer");
    } catch {
      toast.error("Clipboard unavailable");
    }
  };

  const download = () => {
    const blob = new Blob([bufferText()], { type: "text/plain" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `runtime-${runtimeId.slice(0, 8)}-logs.txt`;
    a.click();
    URL.revokeObjectURL(a.href);
  };

  const togglePrevious = async () => {
    if (mode === "previous") { setMode("live"); return; }
    setMode("previous");
    setPrevious(null);
    try {
      const h = await getRuntimeHealth(runtimeId);
      setPrevious(h.pre_crash_logs || "(no previous-container logs)");
    } catch (e) {
      setPrevious(`Failed to load previous logs: ${(e as Error).message}`);
    }
  };

  const iconBtn = (active: boolean) =>
    `p-1.5 rounded hover:bg-secondary ${active ? "text-primary bg-secondary" : "text-muted-foreground"}`;

  return (
    <div className={`flex flex-col min-h-0 ${className ?? ""}`} data-testid="log-viewer">
      {/* ── toolbar ── */}
      <div className="flex items-center gap-2 px-2 py-1.5 border-b bg-card shrink-0">
        <div className="relative">
          <Search className="absolute left-2 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-muted-foreground" />
          <input value={filter} onChange={(e) => setFilter(e.target.value)}
            placeholder="Filter…"
            className="w-44 rounded-md border bg-background pl-7 pr-2 py-1 text-xs" />
        </div>
        <select value={tail} onChange={(e) => setTail(Number(e.target.value))}
          title="Initial tail length"
          className="rounded-md border bg-background px-1.5 py-1 text-xs">
          {TAIL_CHOICES.map((n) => <option key={n} value={n}>tail {n}</option>)}
        </select>
        <button onClick={() => setTimestamps((v) => !v)} title="Toggle timestamps"
          className={iconBtn(timestamps)}><Clock className="h-3.5 w-3.5" /></button>
        <button onClick={() => setWrap((v) => !v)} title="Toggle line wrap"
          className={iconBtn(wrap)}><WrapText className="h-3.5 w-3.5" /></button>
        <button onClick={togglePrevious} title="Previous container (pre-crash) logs"
          className={iconBtn(mode === "previous")}><History className="h-3.5 w-3.5" /></button>
        <span className="ml-auto flex items-center gap-1">
          {error && mode === "live" && (
            <span className="text-[11px] text-muted-foreground mr-1">reconnecting…</span>
          )}
          <button onClick={copy} title="Copy visible lines" className={iconBtn(false)}>
            <Copy className="h-3.5 w-3.5" /></button>
          <button onClick={download} title="Download visible lines" className={iconBtn(false)}>
            <Download className="h-3.5 w-3.5" /></button>
          <button onClick={clear} title="Clear buffer" className={iconBtn(false)}>
            <Eraser className="h-3.5 w-3.5" /></button>
        </span>
      </div>

      {trimmed && mode === "live" && (
        <div className="px-3 py-0.5 text-[11px] text-muted-foreground bg-secondary/50 border-b shrink-0">
          buffer trimmed — showing the most recent lines
        </div>
      )}

      {/* ── body ── */}
      <div className="relative flex-1 min-h-0">
        {mode === "previous" ? (
          previous === null ? (
            <p className="p-3 text-xs text-muted-foreground flex items-center gap-2">
              <Loader2 className="h-3.5 w-3.5 animate-spin" /> Loading previous-container logs…
            </p>
          ) : (
            <pre className="h-full overflow-auto p-2 font-mono text-xs whitespace-pre-wrap break-all bg-background/50">{previous}</pre>
          )
        ) : (
          <>
            <div ref={scrollRef} onScroll={onScroll}
              className="h-full overflow-auto bg-background/50 py-1">
              {visible.length === 0 && (
                <p className="p-3 text-xs text-muted-foreground">
                  {entries.length === 0 ? "Waiting for output…" : "No lines match the filter."}
                </p>
              )}
              {visible.map((e) => (
                <LogRow key={e.seq} entry={e} wrap={wrap} showTs={timestamps} />
              ))}
            </div>
            {!following && newCount > 0 && (
              <button onClick={jumpToLive}
                className="absolute bottom-3 left-1/2 -translate-x-1/2 inline-flex items-center gap-1.5 rounded-full bg-primary text-primary-foreground px-3 py-1 text-xs font-medium shadow hover:opacity-90">
                <ArrowDownToLine className="h-3.5 w-3.5" />
                {newCount} new line{newCount === 1 ? "" : "s"}
              </button>
            )}
          </>
        )}
      </div>
    </div>
  );
}
