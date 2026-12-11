"use client";

import { useEffect, useRef, useState } from "react";
import { DIALOG_OVERLAY, DIALOG_SURFACE, cn } from "@catalyst/ui";
import { SquareTerminal, X } from "lucide-react";
import { inspectStatus, startInspect, stopInspect } from "@/lib/api";
import { bffWsUrl, getFreshToken } from "@/lib/session";
import "@xterm/xterm/css/xterm.css";

/** Inspect a retained (orphaned/stopped) volume: provisions an ephemeral
 * container with the volume mounted at /home/workspace + git, and opens a
 * browser terminal into it (portal xterm -> BFF WS proxy -> compute pod-exec).
 * The container is torn down when the modal closes. */
export function InspectTerminalModal({ namespace, workload, onClose }:
  { namespace: string; workload: string; onClose: () => void }) {
  const termRef = useRef<HTMLDivElement>(null);
  const [phase, setPhase] = useState<"starting" | "ready" | "error">("starting");
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    let cleanup: (() => void) | null = null;

    (async () => {
      try {
        await startInspect(namespace);
        let ready = false;
        for (let i = 0; i < 30 && !cancelled; i++) {
          if ((await inspectStatus(namespace)).ready) { ready = true; break; }
          await new Promise((r) => setTimeout(r, 3000));
        }
        if (cancelled) return;
        if (!ready) { setErr("Inspector container did not start in time."); setPhase("error"); return; }

        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        const { Terminal } = (await import("@xterm/xterm")) as any;
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        const { FitAddon } = (await import("@xterm/addon-fit")) as any;
        if (cancelled || !termRef.current) return;
        const term = new Terminal({
          fontSize: 13,
          fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace",
          cursorBlink: true,
          theme: { background: "#0b0e14", foreground: "#c9d1d9" },
        });
        const fit = new FitAddon();
        term.loadAddon(fit);
        term.open(termRef.current);
        fit.fit();
        setPhase("ready");

        // Fresh token BEFORE opening the socket — compute validates the first
        // frame, and a stale cookie token would kill the session on connect.
        const token = await getFreshToken();
        const ws = new WebSocket(
          bffWsUrl(`/volumes/${encodeURIComponent(namespace)}/inspect/ws/terminal`));
        ws.binaryType = "arraybuffer";
        const enc = new TextEncoder();
        const sendResize = () => {
          if (ws.readyState === WebSocket.OPEN)
            ws.send(JSON.stringify({ resize: { cols: term.cols, rows: term.rows } }));
        };
        ws.onopen = () => { ws.send(JSON.stringify({ token })); sendResize(); };
        ws.onmessage = (ev) => {
          if (ev.data instanceof ArrayBuffer) term.write(new Uint8Array(ev.data));
          else term.write(ev.data as string);
        };
        ws.onclose = () => { try { term.write("\r\n\x1b[90m[session closed]\x1b[0m\r\n"); } catch { /* */ } };
        term.onData((d: string) => { if (ws.readyState === WebSocket.OPEN) ws.send(enc.encode(d)); });
        const onWinResize = () => { try { fit.fit(); sendResize(); } catch { /* */ } };
        window.addEventListener("resize", onWinResize);

        cleanup = () => {
          window.removeEventListener("resize", onWinResize);
          try { ws.close(); } catch { /* */ }
          try { term.dispose(); } catch { /* */ }
        };
      } catch (e) {
        if (!cancelled) { setErr((e as Error).message); setPhase("error"); }
      }
    })();

    return () => {
      cancelled = true;
      cleanup?.();
      stopInspect(namespace).catch(() => {});
    };
  }, [namespace]);

  return (
    <div className={cn(DIALOG_OVERLAY, "flex items-center justify-center p-4")}
      onClick={onClose}>
      <div className={cn(DIALOG_SURFACE, "w-full max-w-4xl flex flex-col")}
        style={{ height: "72vh" }} onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center justify-between border-b px-4 py-2">
          <h2 className="text-sm font-semibold flex items-center gap-2">
            <SquareTerminal className="h-4 w-4 text-primary" /> Inspect volume —{" "}
            <span className="font-mono">{workload}</span>
          </h2>
          <button onClick={onClose} className="p-1 rounded hover:bg-secondary" title="Close (stops the container)">
            <X className="h-4 w-4" />
          </button>
        </div>
        <div className="flex-1 min-h-0 relative bg-[#0b0e14] overflow-hidden">
          <div ref={termRef} className="h-full w-full p-1" />
          {phase !== "ready" && (
            <div className="absolute inset-0 flex items-center justify-center pointer-events-none">
              {phase === "error"
                ? <p className="text-sm text-status-error px-6 text-center">{err}</p>
                : <p className="text-sm text-muted-foreground">Starting inspector container on the volume…</p>}
            </div>
          )}
        </div>
        <div className="border-t px-4 py-1.5 text-xs text-muted-foreground">
          git is installed — <span className="font-mono">git add/commit/push</span> to recover project files.
          The container auto-stops when you close this and after 1h.
        </div>
      </div>
    </div>
  );
}
