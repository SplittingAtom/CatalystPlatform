"use client";

import { useState, useEffect, useCallback } from "react";
import { FileText, RefreshCw, Download, ExternalLink } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { getLogs } from "@/lib/api";

export function LogsTab() {
  const [apiLogs, setApiLogs] = useState<string[]>([]);
  const [uiLogs, setUiLogs] = useState<string[]>([]);
  const [workloadLogs, setWorkloadLogs] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);
  const [lineCount, setLineCount] = useState(100);
  const [autoRefresh, setAutoRefresh] = useState(false);

  const loadLogs = useCallback(async () => {
    setLoading(true);
    const [apiResult, uiResult, workloadResult] = await Promise.all([
      getLogs("api", lineCount),
      getLogs("ui", lineCount),
      getLogs("workload", lineCount),
    ]);

    if (apiResult.data) {
      setApiLogs(apiResult.data.lines);
    }
    if (uiResult.data) {
      setUiLogs(uiResult.data.lines);
    }
    if (workloadResult.data) {
      setWorkloadLogs(workloadResult.data.lines);
    }
    setLoading(false);
  }, [lineCount]);

  useEffect(() => {
    loadLogs();
  }, [loadLogs]);

  useEffect(() => {
    if (!autoRefresh) return;

    const interval = setInterval(loadLogs, 5000);
    return () => clearInterval(interval);
  }, [autoRefresh, loadLogs]);

  function downloadLogs(logs: string[], filename: string) {
    const content = logs.join("\n");
    const blob = new Blob([content], { type: "text/plain" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  }

  function popOutLogs() {
    const popout = window.open("", "CatalystLogs", "width=1000,height=700,menubar=no,toolbar=no");
    if (!popout) return;

    const isDark = document.documentElement.classList.contains("dark");
    const bgColor = isDark ? "#0a0a0a" : "#ffffff";
    const textColor = isDark ? "#fafafa" : "#0a0a0a";
    const borderColor = isDark ? "#27272a" : "#e4e4e7";
    const mutedColor = isDark ? "#a1a1aa" : "#71717a";

    const html = `
      <!DOCTYPE html>
      <html>
      <head>
        <title>Catalyst Logs</title>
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
          .tabs {
            display: flex;
            gap: 8px;
            margin-bottom: 16px;
            flex-shrink: 0;
          }
          .tab {
            padding: 8px 16px;
            border: 1px solid ${borderColor};
            background: transparent;
            color: ${textColor};
            border-radius: 6px;
            cursor: pointer;
            font-size: 14px;
          }
          .tab.active { background: ${textColor}; color: ${bgColor}; }
          .tab:hover:not(.active) { background: ${borderColor}; }
          .log-content {
            flex: 1;
            overflow: auto;
            border: 1px solid ${borderColor};
            border-radius: 6px;
            padding: 16px;
          }
          pre { font-size: 12px; white-space: pre-wrap; word-break: break-all; }
          .info { color: ${mutedColor}; font-size: 12px; margin-bottom: 8px; }
        </style>
      </head>
      <body>
        <div class="header">
          <span class="title">Catalyst Logs</span>
          <span class="info" id="info"></span>
        </div>
        <div class="tabs">
          <button class="tab active" onclick="showTab('api')">API Logs</button>
          <button class="tab" onclick="showTab('ui')">UI Logs</button>
          <button class="tab" onclick="showTab('workload')">Workload</button>
        </div>
        <div class="log-content">
          <pre id="logs"></pre>
        </div>
        <script>
          const logs = {
            api: ${JSON.stringify(apiLogs)},
            ui: ${JSON.stringify(uiLogs)},
            workload: ${JSON.stringify(workloadLogs)}
          };
          let currentTab = 'api';

          function showTab(tab) {
            currentTab = tab;
            document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
            event.target.classList.add('active');
            render();
          }

          function render() {
            const content = logs[currentTab];
            document.getElementById('logs').textContent = content.join('\\n') || 'No logs available';
            document.getElementById('info').textContent = content.length + ' lines from /tmp/' + currentTab + '.log';
          }

          render();

          // Auto-refresh every 5 seconds
          setInterval(async () => {
            try {
              const [apiRes, uiRes, workloadRes] = await Promise.all([
                fetch('${process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000"}/logs?source=api&lines=${lineCount}').then(r => r.json()),
                fetch('${process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000"}/logs?source=ui&lines=${lineCount}').then(r => r.json()),
                fetch('${process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000"}/logs?source=workload&lines=${lineCount}').then(r => r.json())
              ]);
              logs.api = apiRes.lines || [];
              logs.ui = uiRes.lines || [];
              logs.workload = workloadRes.lines || [];
              render();
            } catch (e) {}
          }, 5000);
        </script>
      </body>
      </html>
    `;

    popout.document.write(html);
    popout.document.close();
  }

  function LogViewer({ logs, source }: { logs: string[]; source: string }) {
    return (
      <div className="flex flex-col h-full">
        <div className="flex justify-between items-center flex-shrink-0 mb-2">
          <span className="text-sm text-muted-foreground">
            {logs.length} lines from /tmp/{source}.log
          </span>
          <Button
            variant="outline"
            size="sm"
            onClick={() => downloadLogs(logs, `${source}.log`)}
          >
            <Download className="h-4 w-4 mr-1" />
            Download
          </Button>
        </div>
        <ScrollArea className="flex-1 border rounded-md">
          <pre className="p-4 text-xs font-mono whitespace-pre-wrap">
            {logs.length > 0 ? logs.join("\n") : "No logs available"}
          </pre>
        </ScrollArea>
      </div>
    );
  }

  return (
    <Card className="h-full flex flex-col">
      <CardHeader>
        <div className="flex items-center justify-between">
          <div>
            <CardTitle className="flex items-center gap-2">
              <FileText className="h-5 w-5" />
              Application Logs
            </CardTitle>
            <CardDescription>View API and UI server logs</CardDescription>
          </div>
          <div className="flex items-center gap-2">
            <select
              className="p-2 border rounded-md bg-background text-sm"
              value={lineCount}
              onChange={(e) => setLineCount(Number(e.target.value))}
            >
              <option value={50}>50 lines</option>
              <option value={100}>100 lines</option>
              <option value={200}>200 lines</option>
              <option value={500}>500 lines</option>
            </select>
            <Button
              variant={autoRefresh ? "default" : "outline"}
              size="sm"
              onClick={() => setAutoRefresh(!autoRefresh)}
            >
              {autoRefresh ? "Auto-refresh ON" : "Auto-refresh OFF"}
            </Button>
            <Button variant="outline" size="sm" onClick={loadLogs} disabled={loading}>
              <RefreshCw className={`h-4 w-4 mr-1 ${loading ? "animate-spin" : ""}`} />
              Refresh
            </Button>
            <Button variant="outline" size="sm" onClick={popOutLogs} title="Open in new window">
              <ExternalLink className="h-4 w-4" />
            </Button>
          </div>
        </div>
      </CardHeader>
      <CardContent className="flex-1 overflow-hidden">
        <Tabs defaultValue="api" className="h-full flex flex-col">
          <TabsList className="mb-4 flex-shrink-0">
            <TabsTrigger value="api">API Logs</TabsTrigger>
            <TabsTrigger value="ui">UI Logs</TabsTrigger>
            <TabsTrigger value="workload">Workload</TabsTrigger>
          </TabsList>
          <TabsContent value="api" className="flex-1 overflow-hidden mt-0">
            <LogViewer logs={apiLogs} source="api" />
          </TabsContent>
          <TabsContent value="ui" className="flex-1 overflow-hidden mt-0">
            <LogViewer logs={uiLogs} source="ui" />
          </TabsContent>
          <TabsContent value="workload" className="flex-1 overflow-hidden mt-0">
            <LogViewer logs={workloadLogs} source="workload" />
          </TabsContent>
        </Tabs>
      </CardContent>
    </Card>
  );
}
