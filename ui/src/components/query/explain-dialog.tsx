"use client";

import { useState, useEffect, useCallback } from "react";
import { Copy, Check, RefreshCw, Loader2, Cpu, Zap } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Badge } from "@/components/ui/badge";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { explainSql, explainSqlViaRust, ExplainResult } from "@/lib/api";

interface ExplainDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  sql: string;
  backend: "rest" | "rust";
}

export function ExplainDialog({ open, onOpenChange, sql, backend }: ExplainDialogProps) {
  const [activeTab, setActiveTab] = useState<"plan" | "analyze">("plan");
  const [planResult, setPlanResult] = useState<ExplainResult | null>(null);
  const [analyzeResult, setAnalyzeResult] = useState<ExplainResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  const fetchExplain = useCallback(async (analyze: boolean) => {
    if (!sql.trim()) return;

    setLoading(true);
    setError(null);

    const explainFn = backend === "rust" ? explainSqlViaRust : explainSql;
    const response = await explainFn(sql, analyze);

    if (response.error) {
      setError(response.error);
    } else if (response.data) {
      if (analyze) {
        setAnalyzeResult(response.data);
      } else {
        setPlanResult(response.data);
      }
    }

    setLoading(false);
  }, [sql, backend]);

  // Fetch plan when dialog opens
  useEffect(() => {
    if (open && sql.trim()) {
      // Reset state
      setPlanResult(null);
      setAnalyzeResult(null);
      setError(null);
      setActiveTab("plan");
      // Fetch plan
      fetchExplain(false);
    }
  }, [open, sql, fetchExplain]);

  // Fetch analyze result when switching to that tab (if not already loaded)
  useEffect(() => {
    if (open && activeTab === "analyze" && !analyzeResult && !loading) {
      fetchExplain(true);
    }
  }, [open, activeTab, analyzeResult, loading, fetchExplain]);

  const handleRefresh = () => {
    if (activeTab === "analyze") {
      setAnalyzeResult(null);
    } else {
      setPlanResult(null);
    }
    fetchExplain(activeTab === "analyze");
  };

  const handleCopy = async () => {
    const result = activeTab === "analyze" ? analyzeResult : planResult;
    if (!result) return;

    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(result.plan);
      } else {
        const textarea = document.createElement("textarea");
        textarea.value = result.plan;
        textarea.style.position = "fixed";
        textarea.style.left = "-9999px";
        document.body.appendChild(textarea);
        textarea.select();
        document.execCommand("copy");
        document.body.removeChild(textarea);
      }
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      // Silently fail - clipboard API may not be available in all contexts
    }
  };

  const currentResult = activeTab === "analyze" ? analyzeResult : planResult;
  const backendLabel = backend === "rust" ? "DataFusion" : "DuckDB";
  const BackendIcon = backend === "rust" ? Zap : Cpu;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="!max-w-[84rem] max-h-[80vh] flex flex-col">
        <DialogHeader>
          <div className="flex items-center justify-between pr-8">
            <DialogTitle>Query Execution Plan</DialogTitle>
            <Badge
              variant="secondary"
              className={`flex items-center gap-1 ${
                backend === "rust"
                  ? "bg-orange-100 text-orange-700 dark:bg-orange-900/30 dark:text-orange-400"
                  : "bg-blue-100 text-blue-700 dark:bg-blue-900/30 dark:text-blue-400"
              }`}
            >
              <BackendIcon className="h-3 w-3" />
              {backendLabel}
            </Badge>
          </div>
          <DialogDescription>
            View how the query engine will execute your SQL query
          </DialogDescription>
        </DialogHeader>

        <Tabs value={activeTab} onValueChange={(v) => setActiveTab(v as "plan" | "analyze")} className="flex-1 flex flex-col min-h-0">
          <div className="flex items-center justify-between">
            <TabsList>
              <TabsTrigger value="plan">Plan</TabsTrigger>
              <TabsTrigger value="analyze">Plan + Metrics</TabsTrigger>
            </TabsList>
            <div className="flex gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={handleCopy}
                disabled={!currentResult}
              >
                {copied ? (
                  <Check className="h-4 w-4 mr-1" />
                ) : (
                  <Copy className="h-4 w-4 mr-1" />
                )}
                {copied ? "Copied" : "Copy"}
              </Button>
              <Button
                variant="outline"
                size="sm"
                onClick={handleRefresh}
                disabled={loading}
              >
                <RefreshCw className={`h-4 w-4 mr-1 ${loading ? "animate-spin" : ""}`} />
                Refresh
              </Button>
            </div>
          </div>

          <TabsContent value="plan" className="flex-1 mt-4 min-h-0">
            <PlanContent
              result={planResult}
              loading={loading && activeTab === "plan"}
              error={activeTab === "plan" ? error : null}
            />
          </TabsContent>

          <TabsContent value="analyze" className="flex-1 mt-4 min-h-0">
            <PlanContent
              result={analyzeResult}
              loading={loading && activeTab === "analyze"}
              error={activeTab === "analyze" ? error : null}
            />
          </TabsContent>
        </Tabs>

        {currentResult?.execution_time_ms && (
          <div className="text-sm text-muted-foreground border-t pt-3 mt-2">
            Execution time: {currentResult.execution_time_ms.toFixed(2)}ms
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

interface PlanContentProps {
  result: ExplainResult | null;
  loading: boolean;
  error: string | null;
}

function PlanContent({ result, loading, error }: PlanContentProps) {
  if (loading) {
    return (
      <div className="flex items-center justify-center h-64">
        <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
      </div>
    );
  }

  if (error) {
    return (
      <Alert variant="destructive">
        <AlertDescription className="font-mono text-xs whitespace-pre-wrap">
          {error}
        </AlertDescription>
      </Alert>
    );
  }

  if (!result) {
    return (
      <div className="flex items-center justify-center h-64 text-muted-foreground">
        No execution plan available
      </div>
    );
  }

  return (
    <div className="border rounded-md bg-muted/30 overflow-auto h-[400px]">
      <pre className="p-4 text-xs font-mono whitespace-pre overflow-x-auto">
        {result.plan}
      </pre>
    </div>
  );
}
