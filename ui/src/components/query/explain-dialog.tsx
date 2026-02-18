"use client";

import { useState, useEffect, useCallback, useMemo } from "react";
import {
  Copy,
  Check,
  RefreshCw,
  Loader2,
  Cpu,
  Zap,
  GitGraph,
  FileText,
} from "lucide-react";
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
import {
  ToggleGroup,
  ToggleGroupItem,
} from "@/components/ui/toggle-group";
import { explainSql, explainSqlViaRust, ExplainResult } from "@/lib/api";
import { parsePlan, type PlanNode } from "./explain-plan-parser";
import { ExplainPlanVisual } from "./explain-plan-visual";

type ViewMode = "visual" | "text";

interface ExplainDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  sql: string;
  backend: "rest" | "rust";
}

export function ExplainDialog({
  open,
  onOpenChange,
  sql,
  backend,
}: ExplainDialogProps) {
  const [activeTab, setActiveTab] = useState<"plan" | "analyze">("plan");
  const [viewMode, setViewMode] = useState<ViewMode>("visual");
  const [planResult, setPlanResult] = useState<ExplainResult | null>(null);
  const [analyzeResult, setAnalyzeResult] = useState<ExplainResult | null>(
    null
  );
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  const fetchExplain = useCallback(
    async (analyze: boolean) => {
      if (!sql.trim()) return;

      setLoading(true);
      setError(null);

      try {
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
      } catch (err) {
        setError(
          err instanceof Error ? err.message : "Failed to fetch execution plan"
        );
      } finally {
        setLoading(false);
      }
    },
    [sql, backend]
  );

  // Fetch plan when dialog opens
  useEffect(() => {
    if (open && sql.trim()) {
      setPlanResult(null);
      setAnalyzeResult(null);
      setError(null);
      setActiveTab("plan");
      fetchExplain(false);
    }
  }, [open, sql, fetchExplain]);

  // Fetch analyze result when switching to that tab (lazy)
  useEffect(() => {
    if (open && activeTab === "analyze" && !analyzeResult && !loading && !error) {
      fetchExplain(true);
    }
  }, [open, activeTab, analyzeResult, loading, error, fetchExplain]);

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
      // Silently fail
    }
  };

  const currentResult =
    activeTab === "analyze" ? analyzeResult : planResult;
  const backendLabel = backend === "rust" ? "DataFusion" : "DuckDB";
  const BackendIcon = backend === "rust" ? Zap : Cpu;

  // Parse plans into trees for visual mode (separate per tab)
  const parsedPlanResult: PlanNode | null = useMemo(() => {
    if (!planResult?.plan) return null;
    return parsePlan(planResult.plan, backend);
  }, [planResult?.plan, backend]);

  const parsedAnalyzeResult: PlanNode | null = useMemo(() => {
    if (!analyzeResult?.plan) return null;
    return parsePlan(analyzeResult.plan, backend);
  }, [analyzeResult?.plan, backend]);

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

        <Tabs
          value={activeTab}
          onValueChange={(v) => setActiveTab(v as "plan" | "analyze")}
          className="flex-1 flex flex-col min-h-0"
        >
          <div className="flex items-center justify-between">
            <TabsList>
              <TabsTrigger value="plan">Plan</TabsTrigger>
              <TabsTrigger value="analyze">Plan + Metrics</TabsTrigger>
            </TabsList>
            <div className="flex items-center gap-2">
              <ToggleGroup
                type="single"
                value={viewMode}
                onValueChange={(v) => {
                  if (v) setViewMode(v as ViewMode);
                }}
                size="sm"
              >
                <ToggleGroupItem value="visual" aria-label="Visual view">
                  <GitGraph className="h-4 w-4 mr-1" />
                  Visual
                </ToggleGroupItem>
                <ToggleGroupItem value="text" aria-label="Text view">
                  <FileText className="h-4 w-4 mr-1" />
                  Text
                </ToggleGroupItem>
              </ToggleGroup>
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
                <RefreshCw
                  className={`h-4 w-4 mr-1 ${loading ? "animate-spin" : ""}`}
                />
                Refresh
              </Button>
            </div>
          </div>

          <TabsContent value="plan" className="flex-1 mt-4 min-h-0">
            <PlanContent
              result={planResult}
              parsedPlan={parsedPlanResult}
              viewMode={viewMode}
              loading={loading && activeTab === "plan"}
              error={activeTab === "plan" ? error : null}
            />
          </TabsContent>

          <TabsContent value="analyze" className="flex-1 mt-4 min-h-0">
            <PlanContent
              result={analyzeResult}
              parsedPlan={parsedAnalyzeResult}
              viewMode={viewMode}
              loading={loading && activeTab === "analyze"}
              error={activeTab === "analyze" ? error : null}
            />
          </TabsContent>
        </Tabs>

        {viewMode === "text" && currentResult?.execution_time_ms && (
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
  parsedPlan: PlanNode | null;
  viewMode: ViewMode;
  loading: boolean;
  error: string | null;
}

function PlanContent({
  result,
  parsedPlan,
  viewMode,
  loading,
  error,
}: PlanContentProps) {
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

  if (viewMode === "visual" && parsedPlan) {
    return (
      <div className="h-[460px]">
        <ExplainPlanVisual
          root={parsedPlan}
          executionTime={result.execution_time_ms}
        />
      </div>
    );
  }

  // Text view (original)
  return (
    <div className="border rounded-md bg-muted/30 overflow-auto h-[400px]">
      <pre className="p-4 text-xs font-mono whitespace-pre overflow-x-auto">
        {result.plan}
      </pre>
    </div>
  );
}
