"use client";

import { useState, useEffect, useCallback, useRef } from "react";

// Auto-refresh interval for live log tailing (in milliseconds)
const AUTO_REFRESH_INTERVAL_MS = 2000;
import {
  ArrowDown,
  Download,
  ExternalLink,
  Loader2,
  RefreshCw,
  XCircle,
} from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { getContainerLogs } from "@/lib/infrastructure-api";
import type { ContainerSummary, ContainerLogsResponse } from "@/types/infrastructure";

interface ContainerLogsDialogProps {
  container: ContainerSummary | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export function ContainerLogsDialog({
  container,
  open,
  onOpenChange,
}: ContainerLogsDialogProps) {
  const [logs, setLogs] = useState<string>("");
  const [lineCount, setLineCount] = useState<number>(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [autoRefresh, setAutoRefresh] = useState(false);
  const [tailLines, setTailLines] = useState("100");
  const [isAtBottom, setIsAtBottom] = useState(true);
  const scrollRef = useRef<HTMLPreElement>(null);

  const loadLogs = useCallback(async () => {
    if (!container) return;

    setLoading(true);
    const result = await getContainerLogs(container.id, {
      tail: parseInt(tailLines),
      timestamps: true,
    });

    if (result.data) {
      setLogs(result.data.logs);
      setLineCount(result.data.lines);
      setError(null);
    } else {
      setError(result.error || "Failed to load logs");
    }
    setLoading(false);
  }, [container, tailLines]);

  // Load logs when dialog opens or container changes
  useEffect(() => {
    if (open && container) {
      loadLogs();
    }
  }, [open, container, loadLogs]);

  // Auto-refresh
  useEffect(() => {
    if (!open || !autoRefresh) return;
    const interval = setInterval(loadLogs, AUTO_REFRESH_INTERVAL_MS);
    return () => clearInterval(interval);
  }, [open, autoRefresh, loadLogs]);

  // Auto-scroll to bottom
  useEffect(() => {
    if (isAtBottom && scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [logs, isAtBottom]);

  const handleScroll = () => {
    if (!scrollRef.current) return;
    const { scrollTop, scrollHeight, clientHeight } = scrollRef.current;
    const atBottom = scrollHeight - scrollTop - clientHeight < 50;
    setIsAtBottom(atBottom);
  };

  const scrollToBottom = () => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
      setIsAtBottom(true);
    }
  };

  const downloadLogs = () => {
    if (!logs || !container) return;
    const blob = new Blob([logs], { type: "text/plain" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${container.name}-logs.txt`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const popOutLogs = () => {
    if (!logs || !container) return;
    const popout = window.open(
      "",
      `logs-${container.id}`,
      "width=1000,height=700,menubar=no,toolbar=no"
    );
    if (!popout) return;

    const isDark = document.documentElement.classList.contains("dark");
    const bgColor = isDark ? "#0a0a0a" : "#ffffff";
    const textColor = isDark ? "#fafafa" : "#0a0a0a";
    const borderColor = isDark ? "#27272a" : "#e4e4e7";

    const html = `
      <!DOCTYPE html>
      <html>
      <head>
        <title>Logs: ${container.name}</title>
        <style>
          * { box-sizing: border-box; margin: 0; padding: 0; }
          body {
            font-family: ui-monospace, SFMono-Regular, "SF Mono", Menlo, Monaco, Consolas, monospace;
            background: ${bgColor};
            color: ${textColor};
            padding: 16px;
            height: 100vh;
            display: flex;
            flex-direction: column;
          }
          .header {
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 16px;
            flex-shrink: 0;
          }
          .title { font-size: 18px; font-weight: 600; }
          .info { color: #71717a; font-size: 12px; }
          .log-content {
            flex: 1;
            overflow: auto;
            border: 1px solid ${borderColor};
            border-radius: 6px;
            padding: 16px;
          }
          pre { font-size: 12px; white-space: pre-wrap; word-break: break-all; }
        </style>
      </head>
      <body>
        <div class="header">
          <span class="title">${container.name}</span>
          <span class="info">${lineCount} lines</span>
        </div>
        <div class="log-content">
          <pre>${logs.replace(/</g, "&lt;").replace(/>/g, "&gt;")}</pre>
        </div>
      </body>
      </html>
    `;

    popout.document.write(html);
    popout.document.close();
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-4xl h-[80vh] flex flex-col">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            Container Logs: {container?.name}
          </DialogTitle>
          <DialogDescription>
            {container?.image} - {container?.status}
          </DialogDescription>
        </DialogHeader>

        {/* Controls */}
        <div className="flex items-center justify-between gap-4 pb-2">
          <div className="flex items-center gap-4">
            <div className="flex items-center gap-2">
              <Label htmlFor="tail-lines" className="text-sm whitespace-nowrap">
                Lines:
              </Label>
              <Select value={tailLines} onValueChange={setTailLines}>
                <SelectTrigger id="tail-lines" className="w-[100px]">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="50">50</SelectItem>
                  <SelectItem value="100">100</SelectItem>
                  <SelectItem value="200">200</SelectItem>
                  <SelectItem value="500">500</SelectItem>
                  <SelectItem value="1000">1000</SelectItem>
                </SelectContent>
              </Select>
            </div>
            <div className="flex items-center space-x-2">
              <Switch
                id="auto-refresh-logs"
                checked={autoRefresh}
                onCheckedChange={setAutoRefresh}
              />
              <Label htmlFor="auto-refresh-logs" className="text-sm">
                Auto-refresh
              </Label>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <span className="text-sm text-muted-foreground">
              {lineCount} lines
            </span>
            <Button
              variant="outline"
              size="sm"
              onClick={loadLogs}
              disabled={loading}
            >
              <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} />
            </Button>
            <Button variant="outline" size="sm" onClick={downloadLogs}>
              <Download className="h-4 w-4" />
            </Button>
            <Button variant="outline" size="sm" onClick={popOutLogs}>
              <ExternalLink className="h-4 w-4" />
            </Button>
          </div>
        </div>

        {/* Log Content */}
        <div className="flex-1 min-h-0 relative border rounded-md">
          {loading && !logs ? (
            <div className="flex items-center justify-center h-full">
              <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
            </div>
          ) : error ? (
            <div className="flex flex-col items-center justify-center h-full gap-4">
              <XCircle className="h-12 w-12 text-destructive" />
              <div className="text-center">
                <h3 className="font-medium">Failed to Load Logs</h3>
                <p className="text-sm text-muted-foreground">{error}</p>
              </div>
              <Button onClick={loadLogs} variant="outline">
                <RefreshCw className="h-4 w-4 mr-2" />
                Retry
              </Button>
            </div>
          ) : (
            <>
              <pre
                ref={scrollRef}
                onScroll={handleScroll}
                className="absolute inset-0 overflow-auto p-4 text-xs font-mono whitespace-pre-wrap break-all"
              >
                {logs || "No logs available"}
              </pre>
              {!isAtBottom && logs && (
                <Button
                  variant="secondary"
                  size="sm"
                  className="absolute bottom-4 right-4 shadow-lg"
                  onClick={scrollToBottom}
                >
                  <ArrowDown className="h-4 w-4 mr-1" />
                  Scroll to bottom
                </Button>
              )}
            </>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
