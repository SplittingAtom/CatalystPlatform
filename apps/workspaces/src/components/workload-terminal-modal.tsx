"use client";

import { useEffect, useRef, useState } from "react";
import { ChevronDown, ChevronUp, Search, SquareTerminal, X } from "lucide-react";
import { DialogClose, DialogTitle, Modal, readTheme } from "@catalyst/ui";
import { getTerminalTheme } from "@catalyst/tokens/xterm";
import { bffWsUrl, getFreshToken } from "@/lib/session";
import { foundrySplash } from "@/lib/terminal-art";
import type { Workload } from "@/lib/workload";
import "@xterm/xterm/css/xterm.css";

/** Shell session on a RUNNING Workload's pod: portal xterm → BFF WS proxy →
 * compute pod-exec. Loads the full addon suite: fit (+ResizeObserver refit),
 * webgl (with DOM fallback), attach, search, web-links, unicode11, image. */
export function WorkloadTerminalModal({ workload, onClose }: {
  workload: Workload; onClose: () => void;
}) {
  const termRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<{ next: (q: string) => void; prev: (q: string) => void } | null>(null);
  const focusTerminal = useRef<(() => void) | null>(null);
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState<"connecting" | "ready" | "closed" | "error">("connecting");
  const [err, setErr] = useState<string | null>(null);
  const [theme] = useState(() => getTerminalTheme(readTheme()));

  useEffect(() => {
    let cancelled = false;
    let cleanup: (() => void) | null = null;

    (async () => {
      try {
        const [
          { Terminal }, { FitAddon }, { AttachAddon }, { SearchAddon },
          { WebLinksAddon }, { Unicode11Addon }, { ImageAddon }, { WebglAddon },
        ] = await Promise.all([
          import("@xterm/xterm"),
          import("@xterm/addon-fit"),
          import("@xterm/addon-attach"),
          import("@xterm/addon-search"),
          import("@xterm/addon-web-links"),
          import("@xterm/addon-unicode11"),
          import("@xterm/addon-image"),
          import("@xterm/addon-webgl"),
        ]);
        if (cancelled || !termRef.current) return;

        const term = new Terminal({
          fontSize: 13,
          fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace",
          cursorBlink: true,
          scrollback: 5000,
          allowProposedApi: true, // unicode11 + image addons need it
          theme: getTerminalTheme(readTheme()),
        });

        const fit = new FitAddon();
        term.loadAddon(fit);
        const search = new SearchAddon();
        term.loadAddon(search);
        term.loadAddon(new WebLinksAddon());
        term.loadAddon(new Unicode11Addon());
        term.unicode.activeVersion = "11";
        term.loadAddon(new ImageAddon());

        term.open(termRef.current);
        try {
          const webgl = new WebglAddon();
          webgl.onContextLoss(() => webgl.dispose());
          term.loadAddon(webgl);
        } catch { /* no GPU/canvas — the DOM renderer still works */ }
        fit.fit();
        term.focus();
        focusTerminal.current = () => term.focus();

        searchRef.current = {
          next: (q) => { if (q) search.findNext(q); },
          prev: (q) => { if (q) search.findPrevious(q); },
        };

        foundrySplash(workload).forEach((line) => term.writeln(line));

        // Fresh token BEFORE opening the socket — compute validates the first
        // frame, and a stale cookie token would kill the session on connect.
        const token = await getFreshToken();
        const ws = new WebSocket(bffWsUrl(`/runtimes/${workload.id}/ws/terminal`));
        ws.binaryType = "arraybuffer";
        const sendResize = () => {
          if (ws.readyState === WebSocket.OPEN)
            ws.send(JSON.stringify({ resize: { cols: term.cols, rows: term.rows } }));
        };
        ws.onopen = () => {
          ws.send(JSON.stringify({ token }));
          sendResize();
          setStatus("ready");
        };
        ws.onclose = () => {
          setStatus((s) => (s === "error" ? s : "closed"));
          try { term.write("\r\n\x1b[90m[session closed]\x1b[0m\r\n"); } catch { /* disposed */ }
        };
        ws.onerror = () => { setErr("Connection failed"); setStatus("error"); };
        // Attach pipes ws→terminal and keyboard→ws; the wrapper encodes
        // xterm's string stdin to the binary frames the relay expects (text
        // frames are reserved for JSON control messages like resize).
        term.loadAddon(new AttachAddon(stdinSocket(ws), { bidirectional: true }));

        const refit = () => { try { fit.fit(); sendResize(); } catch { /* disposed */ } };
        const observer = new ResizeObserver(refit);
        observer.observe(termRef.current);
        window.addEventListener("resize", refit);

        cleanup = () => {
          observer.disconnect();
          window.removeEventListener("resize", refit);
          try { ws.close(); } catch { /* already closed */ }
          try { term.dispose(); } catch { /* already disposed */ }
        };
      } catch (e) {
        if (!cancelled) { setErr((e as Error).message); setStatus("error"); }
      }
    })();

    return () => { cancelled = true; cleanup?.(); };
  }, [workload]);

  // Escape leaves the search box for the shell; it must not end the session.
  const onSearchEscape = (e: React.KeyboardEvent) => {
    if (e.key !== "Escape") return;
    e.preventDefault();
    focusTerminal.current?.();
  };
  const onSearchKey = (e: React.KeyboardEvent) => {
    if (e.key !== "Enter") return;
    if (e.shiftKey) searchRef.current?.prev(query);
    else searchRef.current?.next(query);
  };

  return (
    <Modal onClose={onClose} closeOnOutsideClick className="max-w-5xl flex flex-col"
        style={{ height: "78vh" }}>
      <div className="flex items-center gap-3 border-b px-4 py-2">
        <DialogTitle className="text-sm flex items-center gap-2 min-w-0">
          <SquareTerminal className="h-4 w-4 text-primary shrink-0" /> Terminal —{" "}
          <span className="font-mono truncate">{workload.name}</span>
        </DialogTitle>
        <StatusPill status={status} />
        <div className="ml-auto flex items-center gap-2">
          <div onKeyDown={onSearchEscape} className="flex items-center gap-1 rounded-md border px-2 py-1">
            <Search className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
            <input aria-label="Search output" value={query} onChange={(e) => setQuery(e.target.value)}
              onKeyDown={onSearchKey} placeholder="Search output…"
              className="bg-transparent text-xs outline-none w-36" />
            <button onClick={() => searchRef.current?.prev(query)} aria-label="Previous match"
              className="p-0.5 rounded hover:bg-secondary">
              <ChevronUp className="h-3.5 w-3.5" />
            </button>
            <button onClick={() => searchRef.current?.next(query)} aria-label="Next match"
              className="p-0.5 rounded hover:bg-secondary">
              <ChevronDown className="h-3.5 w-3.5" />
            </button>
          </div>
          <DialogClose className="p-1 rounded hover:bg-secondary"
            aria-label="Close terminal">
            <X className="h-4 w-4" />
          </DialogClose>
        </div>
      </div>
      <div className="flex-1 min-h-0 relative overflow-hidden rounded-b-lg"
        style={{ background: theme.background }}>
        <div ref={termRef} data-escape-passthrough className="h-full w-full p-2" />
        {status === "error" && (
          <div className="absolute inset-0 flex items-center justify-center pointer-events-none">
            <p className="text-sm text-status-error px-6 text-center">{err}</p>
          </div>
        )}
      </div>
    </Modal>
  );
}

function StatusPill({ status }: { status: string }) {
  const tone = status === "ready" ? "text-status-success"
    : status === "error" ? "text-status-error" : "text-muted-foreground";
  return <span className={`text-xs shrink-0 ${tone}`}>{status}</span>;
}

/** WebSocket facade for the attach addon: encodes string stdin to binary
 * frames and drops writes until the socket is open (typing during connect
 * would otherwise throw inside the addon). */
function stdinSocket(ws: WebSocket): WebSocket {
  const enc = new TextEncoder();
  return new Proxy(ws, {
    get(target, prop) {
      if (prop === "send") {
        return (data: string | ArrayBufferLike | ArrayBufferView) => {
          if (target.readyState !== WebSocket.OPEN) return;
          if (typeof data === "string") target.send(enc.encode(data));
          else target.send(data as ArrayBuffer);
        };
      }
      const value = Reflect.get(target, prop);
      return typeof value === "function" ? value.bind(target) : value;
    },
    set(target, prop, value) {
      return Reflect.set(target, prop, value);
    },
  }) as WebSocket;
}
