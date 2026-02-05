"use client";

import { useRef, useEffect, useCallback } from "react";
import { Terminal, type IDisposable } from "@xterm/xterm";
import { FitAddon } from "@xterm/addon-fit";
import { WebLinksAddon } from "@xterm/addon-web-links";
import { useTheme } from "next-themes";
import { getAuthToken } from "@/lib/api";
import { getTerminalTheme } from "./terminal-themes";
import { useTerminalContext } from "./terminal-provider";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

/** Convert HTTP URL to WebSocket URL */
function toWsUrl(httpUrl: string): string {
  return httpUrl.replace(/^http/, "ws");
}

// ttyd protocol uses ASCII character command bytes:
// Client->Server: '0' (0x30) = input, '1' (0x31) = resize
// Server->Client: '0' (0x30) = output, '1' (0x31) = window title, '2' (0x32) = options
const TTYD_INPUT = 0x30; // ASCII '0'
const TTYD_RESIZE = 0x31; // ASCII '1'
const TTYD_OUTPUT = 0x30; // ASCII '0'

/** Build a ttyd resize message (command byte '1' + JSON payload). */
function buildResizeMessage(cols: number, rows: number): ArrayBuffer {
  const encoder = new TextEncoder();
  const payload = encoder.encode(JSON.stringify({ columns: cols, rows: rows }));
  const buf = new Uint8Array(payload.length + 1);
  buf[0] = TTYD_RESIZE;
  buf.set(payload, 1);
  return buf.buffer;
}

export function useTerminal(containerRef: React.RefObject<HTMLDivElement | null>) {
  const terminalRef = useRef<Terminal | null>(null);
  const fitAddonRef = useRef<FitAddon | null>(null);
  const wsRef = useRef<WebSocket | null>(null);
  const onDataDisposableRef = useRef<IDisposable | null>(null);
  const reconnectTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const reconnectAttemptRef = useRef(0);
  const mountedRef = useRef(true);
  const { theme } = useTheme();
  const { isOpen, isMinimized, setConnectionStatus } = useTerminalContext();

  const cleanup = useCallback(() => {
    if (reconnectTimerRef.current) {
      clearTimeout(reconnectTimerRef.current);
      reconnectTimerRef.current = null;
    }
    if (onDataDisposableRef.current) {
      onDataDisposableRef.current.dispose();
      onDataDisposableRef.current = null;
    }
    if (wsRef.current) {
      wsRef.current.onclose = null;
      wsRef.current.onerror = null;
      wsRef.current.onmessage = null;
      wsRef.current.close();
      wsRef.current = null;
    }
  }, []);

  const connect = useCallback(() => {
    if (!mountedRef.current) return;

    const term = terminalRef.current;
    if (!term) return;

    cleanup();
    setConnectionStatus("connecting");

    const wsBase = toWsUrl(API_BASE);
    const url = `${wsBase}/terminal/ws`;

    const ws = new WebSocket(url);
    ws.binaryType = "arraybuffer";
    wsRef.current = ws;

    ws.onopen = () => {
      if (!mountedRef.current) return;

      // Send auth token as first message (not in URL)
      const token = getAuthToken();
      ws.send(JSON.stringify({ token: token || "" }));

      reconnectAttemptRef.current = 0;

      // Send initial terminal size
      ws.send(buildResizeMessage(term.cols, term.rows));
    };

    ws.onmessage = (event) => {
      if (!mountedRef.current) return;
      if (event.data instanceof ArrayBuffer) {
        const data = new Uint8Array(event.data);
        if (data.length > 0 && data[0] === TTYD_OUTPUT) {
          // First output confirms full pipeline is live (API auth + ttyd handshake)
          setConnectionStatus("connected");
          // Output data (ttyd command byte '0')
          term.write(data.slice(1));
        }
        // Ignore window title (0x31) and options (0x32) messages
      } else if (typeof event.data === "string") {
        term.write(event.data);
      }
    };

    ws.onclose = (event) => {
      if (!mountedRef.current) return;
      setConnectionStatus("disconnected");

      // Don't reconnect on auth failures
      if (event.code === 4401 || event.code === 4403) {
        term.write(`\r\n\x1b[31m${event.reason || "Access denied"}\x1b[0m\r\n`);
        return;
      }

      // Reconnect with exponential backoff
      const attempt = reconnectAttemptRef.current;
      if (attempt < 5) {
        const delay = Math.min(1000 * Math.pow(2, attempt), 30000);
        term.write(`\r\n\x1b[33mDisconnected. Reconnecting in ${delay / 1000}s...\x1b[0m\r\n`);
        reconnectAttemptRef.current = attempt + 1;
        reconnectTimerRef.current = setTimeout(() => {
          if (mountedRef.current) connect();
        }, delay);
      } else {
        term.write("\r\n\x1b[31mConnection failed after 5 attempts. Reopen terminal to retry.\x1b[0m\r\n");
      }
    };

    ws.onerror = () => {
      // onclose will fire after this
    };

    // Dispose previous onData listener before registering a new one
    if (onDataDisposableRef.current) {
      onDataDisposableRef.current.dispose();
    }

    // Terminal input -> WebSocket
    onDataDisposableRef.current = term.onData((data) => {
      if (ws.readyState === WebSocket.OPEN) {
        const encoded = new TextEncoder().encode(data);
        const buf = new Uint8Array(encoded.length + 1);
        buf[0] = TTYD_INPUT; // ttyd input command byte '0'
        buf.set(encoded, 1);
        ws.send(buf.buffer);
      }
    });
  }, [cleanup, setConnectionStatus]);

  // Initialize terminal
  useEffect(() => {
    mountedRef.current = true;

    if (!isOpen || isMinimized || !containerRef.current) return;

    // Already initialized — just refit
    if (terminalRef.current) {
      const fitAddon = fitAddonRef.current;
      if (fitAddon) {
        requestAnimationFrame(() => {
          try {
            fitAddon.fit();
          } catch {
            // ignore
          }
        });
      }
      return;
    }

    const currentTheme = theme || "dark";

    const term = new Terminal({
      fontFamily: '"Geist Mono", "JetBrains Mono", "Fira Code", monospace',
      fontSize: 14,
      lineHeight: 1.2,
      cursorBlink: true,
      cursorStyle: "block",
      scrollback: 5000,
      theme: getTerminalTheme(currentTheme),
      allowProposedApi: true,
    });

    const fitAddon = new FitAddon();
    const webLinksAddon = new WebLinksAddon();

    term.loadAddon(fitAddon);
    term.loadAddon(webLinksAddon);

    terminalRef.current = term;
    fitAddonRef.current = fitAddon;

    term.open(containerRef.current);

    requestAnimationFrame(() => {
      try {
        fitAddon.fit();
      } catch {
        // ignore
      }
    });

    // Connect after terminal is ready
    connect();

    return () => {
      mountedRef.current = false;
      cleanup();
      term.dispose();
      terminalRef.current = null;
      fitAddonRef.current = null;
    };
    // Deps intentionally limited — terminal should only init/destroy
    // when open/minimized state changes, not on every connect/cleanup
    // reference change.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isOpen, isMinimized]);

  // Update theme
  useEffect(() => {
    const term = terminalRef.current;
    if (term && theme) {
      term.options.theme = getTerminalTheme(theme);
    }
  }, [theme]);

  // Refit on window resize
  useEffect(() => {
    const fitAddon = fitAddonRef.current;
    if (!fitAddon || !isOpen || isMinimized) return;

    const handleResize = () => {
      requestAnimationFrame(() => {
        try {
          fitAddon.fit();
        } catch {
          // ignore
        }
      });
    };

    window.addEventListener("resize", handleResize);
    return () => window.removeEventListener("resize", handleResize);
  }, [isOpen, isMinimized]);

  /** Call after panel height changes to refit the terminal. */
  const fit = useCallback(() => {
    const fitAddon = fitAddonRef.current;
    if (fitAddon) {
      requestAnimationFrame(() => {
        try {
          fitAddon.fit();
        } catch {
          // ignore
        }

        // Send new size to ttyd (debounced implicitly by requestAnimationFrame)
        const term = terminalRef.current;
        const ws = wsRef.current;
        if (term && ws && ws.readyState === WebSocket.OPEN) {
          ws.send(buildResizeMessage(term.cols, term.rows));
        }
      });
    }
  }, []);

  const focus = useCallback(() => {
    terminalRef.current?.focus();
  }, []);

  return { fit, focus };
}
