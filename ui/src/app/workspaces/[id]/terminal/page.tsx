"use client";

import { use, useEffect, useRef, useState } from "react";
import { Terminal as TerminalIcon } from "lucide-react";
import { Terminal, type IDisposable } from "@xterm/xterm";
import { FitAddon } from "@xterm/addon-fit";
import { WebLinksAddon } from "@xterm/addon-web-links";
import { useTheme } from "next-themes";
import { useAuth } from "@/components/auth/auth-provider";
import { getAuthToken } from "@/lib/api";
import { getTerminalTheme } from "@/components/terminal/terminal-themes";
import { getWorkspace } from "@/lib/api/compute";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

function toWsUrl(httpUrl: string): string {
  return httpUrl.replace(/^http/, "ws");
}

type Status = "connecting" | "connected" | "error" | "closed";

/**
 * Dedicated full-window terminal route.
 *
 * Opened via ``window.open(`/workspaces/${id}/terminal`, ...)`` from the
 * Workspaces page so the user gets a pop-out terminal per workspace. Auth
 * token comes from the shared AuthProvider — same localStorage-backed
 * Supabase session the parent window uses — so no explicit token handoff
 * is needed.
 */
export default function WorkspaceTerminalPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id: workspaceId } = use(params);
  const { user, isLoading: authLoading, authEnabled } = useAuth();
  const isAuthenticated = !authEnabled || !!user;
  const [workspaceName, setWorkspaceName] = useState<string>("");
  const containerRef = useRef<HTMLDivElement>(null);
  const termRef = useRef<Terminal | null>(null);
  const fitRef = useRef<FitAddon | null>(null);
  const wsRef = useRef<WebSocket | null>(null);
  const onDataRef = useRef<IDisposable | null>(null);
  const [status, setStatus] = useState<Status>("connecting");
  const { theme } = useTheme();

  // Fetch the workspace name so the tab title is useful.
  useEffect(() => {
    if (authLoading || !isAuthenticated) return;
    let cancelled = false;
    getWorkspace(workspaceId).then((r) => {
      if (cancelled || !r.data) return;
      setWorkspaceName(r.data.name);
      document.title = `Terminal — ${r.data.name}`;
    });
    return () => {
      cancelled = true;
    };
  }, [workspaceId, authLoading, isAuthenticated]);

  useEffect(() => {
    if (authLoading || !isAuthenticated) return;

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

    // Defer so the container has real layout dimensions.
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
        const token = getAuthToken();
        ws.send(JSON.stringify({ token: token ?? "" }));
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
        term.write(new Uint8Array(ev.data as ArrayBuffer));
      };

      ws.onclose = () => setStatus("closed");
      ws.onerror = () => setStatus("error");

      onDataRef.current = term.onData((data) => {
        if (ws.readyState !== WebSocket.OPEN) return;
        ws.send(new TextEncoder().encode(data));
      });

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
      (term as Terminal & { __onResize?: () => void }).__onResize = onResize;
    }, 0);

    return () => {
      disposed = true;
      window.clearTimeout(timer);
      const onResize = (
        termRef.current as unknown as { __onResize?: () => void }
      )?.__onResize;
      if (onResize) window.removeEventListener("resize", onResize);
      cleanup();
    };
  }, [workspaceId, theme, authLoading, isAuthenticated]);

  if (authLoading) {
    return (
      <div className="h-screen flex items-center justify-center text-muted-foreground text-sm">
        Loading…
      </div>
    );
  }

  if (!isAuthenticated) {
    return (
      <div className="h-screen flex items-center justify-center text-sm">
        You must be signed in to use the workspace terminal.
      </div>
    );
  }

  const statusLabel: Record<Status, string> = {
    connecting: "connecting…",
    connected: "connected",
    error: "connection error",
    closed: "disconnected",
  };

  const statusColor: Record<Status, string> = {
    connecting: "text-amber-500",
    connected: "text-green-500",
    error: "text-red-500",
    closed: "text-neutral-400",
  };

  return (
    <div className="h-screen flex flex-col bg-black">
      <header className="flex items-center gap-2 px-4 h-9 border-b border-neutral-800 text-xs font-mono text-neutral-300 shrink-0">
        <TerminalIcon className="h-3.5 w-3.5" />
        <span className="font-semibold">
          {workspaceName || "Workspace"}
        </span>
        <span className="text-neutral-500">/ terminal</span>
        <span className={`ml-auto ${statusColor[status]}`}>
          ● {statusLabel[status]}
        </span>
      </header>
      <div
        ref={containerRef}
        className="flex-1 overflow-hidden"
        style={{ padding: "8px" }}
      />
    </div>
  );
}
