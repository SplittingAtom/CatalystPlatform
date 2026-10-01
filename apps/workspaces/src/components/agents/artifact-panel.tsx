"use client";

import { useEffect, useMemo, useState } from "react";
import { Check, Copy, Download, FileCode2, FileText, Image as ImageIcon, LayoutTemplate, PanelRight } from "lucide-react";
import { EmptyState } from "@catalyst/ui";
import { buildSrcDoc, downloadName, highlight, SANDBOX } from "@/lib/artifact-view";
import type { ArtifactKind } from "@/lib/turn-reducer";

export interface ArtifactItem {
  id: string;
  kind: ArtifactKind;
  title: string;
  bytes: number;
  language?: string;
  /** Present when it arrived live or was already fetched; otherwise `loadBody` fetches it. */
  content?: string;
  createdAt?: string;
}

export interface ArtifactPanelProps {
  artifacts: ArtifactItem[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  loadBody: (id: string) => Promise<string>;
}

const ICON: Record<ArtifactKind, typeof FileCode2> = { html: LayoutTemplate, svg: ImageIcon, code: FileCode2, markdown: FileText };

/** Right pane (D10): the session's artifacts; html/svg in a sandboxed srcdoc
 * frame with an in-document CSP, code/markdown in a highlighted view with
 * copy/download. Bodies are fetched from the record on demand (reopen). */
export function ArtifactPanel({ artifacts, selectedId, onSelect, loadBody }: ArtifactPanelProps) {
  const selected = artifacts.find((a) => a.id === selectedId) ?? null;
  const [bodies, setBodies] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const body = selected ? (selected.content ?? bodies[selected.id]) : undefined;

  useEffect(() => {
    if (!selected || body !== undefined) return;
    let cancelled = false;
    setError(null);
    loadBody(selected.id)
      .then((text) => { if (!cancelled) setBodies((prev) => ({ ...prev, [selected.id]: text })); })
      .catch((e) => { if (!cancelled) setError(e instanceof Error ? e.message : String(e)); });
    return () => { cancelled = true; };
  }, [selected, body, loadBody]);

  return (
    <aside className="hidden xl:flex w-[26rem] shrink-0 flex-col border-l pl-4" data-testid="artifact-panel">
      {artifacts.length === 0 ? (
        <EmptyState icon={<PanelRight />} title="Artifacts" description="Charts, pages and code your agent creates will open here." />
      ) : (
        <>
          <ul className="mb-3 max-h-40 space-y-0.5 overflow-y-auto" data-testid="artifact-list">
            {artifacts.map((a) => {
              const Icon = ICON[a.kind];
              return (
                <li key={a.id}>
                  <button type="button" onClick={() => onSelect(a.id)} aria-current={a.id === selectedId ? "true" : undefined}
                    className={`flex w-full items-center gap-2 rounded-md px-2 py-1 text-left text-sm ${a.id === selectedId ? "bg-primary/10 text-primary" : "text-muted-foreground hover:text-foreground hover:bg-secondary/60"}`}>
                    <Icon className="h-3.5 w-3.5 shrink-0" />
                    <span className="truncate">{a.title}</span>
                    <span className="ml-auto text-[10px] uppercase tracking-wider">{a.kind}{a.language ? ` · ${a.language}` : ""}</span>
                  </button>
                </li>
              );
            })}
          </ul>
          {selected && <ArtifactView item={selected} body={body} error={error} />}
        </>
      )}
    </aside>
  );
}

function ArtifactView({ item, body, error }: { item: ArtifactItem; body: string | undefined; error: string | null }) {
  const [copied, setCopied] = useState(false);
  const filename = downloadName(item.title, item.kind, item.language);
  const href = useMemo(() => (body === undefined ? undefined : `data:text/plain;charset=utf-8,${encodeURIComponent(body)}`), [body]);
  const copy = async () => {
    if (body === undefined) return;
    try {
      await navigator.clipboard.writeText(body);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch (e) {
      console.warn("copy failed:", e);
    }
  };
  return (
    <div className="flex min-h-0 flex-1 flex-col" data-testid="artifact-view" data-kind={item.kind}>
      <div className="mb-2 flex items-center gap-2 text-xs">
        <span className="truncate font-medium">{item.title}</span>
        <span className="text-muted-foreground">{item.bytes} bytes</span>
        <button type="button" onClick={copy} disabled={body === undefined} className="ml-auto inline-flex items-center gap-1 rounded-md border px-2 py-0.5 disabled:opacity-50">
          {copied ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />} {copied ? "Copied" : "Copy"}
        </button>
        <a href={href} download={filename} aria-disabled={href === undefined} className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 ${href ? "" : "pointer-events-none opacity-50"}`}>
          <Download className="h-3 w-3" /> Download
        </a>
      </div>
      {error && <p className="text-xs text-status-error">{error}</p>}
      {body === undefined && !error && <p className="text-xs text-muted-foreground">Loading artifact…</p>}
      {body !== undefined && (item.kind === "html" || item.kind === "svg") && (
        <iframe title={item.title} sandbox={SANDBOX} srcDoc={buildSrcDoc(item.kind, body)} referrerPolicy="no-referrer"
          className="min-h-[24rem] flex-1 rounded-md border bg-white" data-testid="artifact-frame" />
      )}
      {body !== undefined && (item.kind === "code" || item.kind === "markdown") && (
        <pre className="min-h-0 flex-1 overflow-auto rounded-md border bg-muted/40 p-3 text-xs" data-testid="artifact-code">
          {highlight(body, item.kind === "markdown" ? "markdown" : item.language).map((t, i) => (
            <span key={i} data-token={t.kind} className={
              t.kind === "keyword" ? "text-primary font-medium" : t.kind === "string" ? "text-status-success" : t.kind === "comment" ? "text-muted-foreground italic" : t.kind === "number" ? "text-status-warning" : ""
            }>{t.text}</span>
          ))}
        </pre>
      )}
    </div>
  );
}
