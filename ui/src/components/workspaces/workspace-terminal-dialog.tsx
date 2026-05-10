"use client";

import { useEffect, useRef, useState } from "react";
import { Terminal as TerminalIcon } from "lucide-react";
import { Terminal, type IDisposable } from "@xterm/xterm";
import { FitAddon } from "@xterm/addon-fit";
import { WebLinksAddon } from "@xterm/addon-web-links";
import { useTheme } from "next-themes";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { getAuthToken } from "@/lib/api";
import { getTerminalTheme } from "@/components/terminal/terminal-themes";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

function toWsUrl(httpUrl: string): string {
  return httpUrl.replace(/^http/, "ws");
}

interface Props {
  workspaceId: string;
  workspaceName: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

type Status = "connecting" | "connected" | "error" | "closed";

/**
 * In-pod interactive shell for a workspace.
 *
 * WS protocol (see api/routes/compute_ws.py):
 *   - Client → server: binary stdin bytes, or text JSON {"resize":{"cols","rows"}}.
 *   - Server → client: binary stdout/stderr bytes, or text error messages.
 *
 * Auth: first frame is JSON {"token":"<jwt>"}. No token in the URL.
 */
export function WorkspaceTerminalDialog({
  workspaceId,
  workspaceName,
  open,
  onOpenChange,
}: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const termRef = useRef<Terminal | null>(null);
  const fitRef = useRef<FitAddon | null>(null);
  const wsRef = useRef<WebSocket | null>(null);
  const onDataRef = useRef<IDisposable | null>(null);
  const [status, setStatus] = useState<Status>("connecting");
  const { theme } = useTheme();

  useEffect(() => {
    if (!open) return;

    let disposed = false;

    function cleanup() {
      onDataRef.current?.dispose();
      onDataRef.current = null;
      if (wsRef.current) {
        wsRef.current.onopen = null;
        wsRef.current.onclose = null;
        wsRef.current.onerror = null;
        wsRef.current.onmessage = null;
        wsRef.current.close();
        wsRef.current = null;
      }
      termRef.current?.dispose();
      termRef.current = null;
      fitRef.current = null;
    }

    // Defer one tick so the Dialog's children are mounted and the container
    // has real layout dimensions before xterm initializes.
    const timer = window.setTimeout(() => {
      if (disposed || !containerRef.current) return;

      const themeColors = getTerminalTheme((theme ?? "dark") as string);
      const term = new Terminal({
        cursorBlink: true,
        fontFamily:
          '"JetBrains Mono", "Menlo", "Monaco", "Courier New", monospace',
        fontSize: 13,
        theme: themeColors,
        convertEol: true,
      });
      const fit = new FitAddon();
      term.loadAddon(fit);
      term.loadAddon(new WebLinksAddon());
      term.open(containerRef.current);
      fit.fit();
      term.focus();
      termRef.current = term;
      fitRef.current = fit;

      const wsUrl = `${toWsUrl(API_BASE)}/workspaces/${workspaceId}/ws/terminal`;
      const ws = new WebSocket(wsUrl);
      ws.binaryType = "arraybuffer";
      wsRef.current = ws;
      setStatus("connecting");

      ws.onopen = () => {
        // Auth handshake.
        const token = getAuthToken();
        ws.send(JSON.stringify({ token: token ?? "" }));
        // Send initial size so the pty matches the terminal widget.
        ws.send(
          JSON.stringify({
            resize: { cols: term.cols, rows: term.rows },
          }),
        );
        setStatus("connected");
      };

      ws.onmessage = (ev) => {
        if (typeof ev.data === "string") {
          term.write(ev.data);
          return;
        }
        const bytes = new Uint8Array(ev.data as ArrayBuffer);
        term.write(bytes);
      };

      ws.onclose = () => {
        setStatus("closed");
      };
      ws.onerror = () => {
        setStatus("error");
      };

      onDataRef.current = term.onData((data) => {
        if (ws.readyState !== WebSocket.OPEN) return;
        // xterm onData is UTF-8 text; send as bytes so the pod sees exact
        // keystrokes (including escape sequences).
        const encoder = new TextEncoder();
        ws.send(encoder.encode(data));
      });

      // Resize handler.
      const onResize = () => {
        if (!fitRef.current || !termRef.current || !wsRef.current) return;
        fitRef.current.fit();
        if (wsRef.current.readyState === WebSocket.OPEN) {
          wsRef.current.send(
            JSON.stringify({
              resize: {
                cols: termRef.current.cols,
                rows: termRef.current.rows,
              },
            }),
          );
        }
      };
      window.addEventListener("resize", onResize);
      // Store the handler in the terminal instance for cleanup.
      (term as Terminal & { __onResize?: () => void }).__onResize = onResize;
    }, 0);

    return () => {
      disposed = true;
      window.clearTimeout(timer);
      const onResize = (termRef.current as unknown as { __onResize?: () => void })?.__onResize;
      if (onResize) window.removeEventListener("resize", onResize);
      cleanup();
    };
  }, [open, workspaceId, theme]);

  const statusLabel: Record<Status, string> = {
    connecting: "connecting…",
    connected: "connected",
    error: "connection error",
    closed: "disconnected",
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-4xl h-[70vh] flex flex-col p-0 gap-0">
        <DialogHeader className="p-4 pb-2 border-b">
          <DialogTitle className="flex items-center gap-2 text-sm">
            <TerminalIcon className="h-4 w-4" /> Terminal — {workspaceName}
            <span className="ml-auto text-xs text-muted-foreground font-normal">
              {statusLabel[status]}
            </span>
          </DialogTitle>
        </DialogHeader>
        <div
          ref={containerRef}
          className="flex-1 bg-black overflow-hidden"
          style={{ padding: "8px" }}
        />
      </DialogContent>
    </Dialog>
  );
}
