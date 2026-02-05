"use client";

/**
 * Pipeline Toolbar
 * Controls for pipeline execution, undo, reset, etc.
 */

import { useState } from "react";
import {
  Play,
  Undo2,
  RotateCcw,
  Trash2,
  Code,
  Save,
  Loader2,
  Copy,
  Check,
  FileCode,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { ScrollArea } from "@/components/ui/scroll-area";
import { usePipeline } from "./context/pipeline-context";
import { SaveAsGistDialog } from "./save-as-gist-dialog";

interface PipelineToolbarProps {
  onSave?: () => void;
  saving?: boolean;
}

export function PipelineToolbar({ onSave, saving }: PipelineToolbarProps) {
  const {
    state,
    enabledNodeCount,
    executePreview,
    applyOperations,
    undo,
    reset,
    clearPipeline,
    getCode,
    getFunctionCode,
  } = usePipeline();

  const [codeDialogOpen, setCodeDialogOpen] = useState(false);
  const [code, setCode] = useState("");
  const [loadingCode, setLoadingCode] = useState(false);
  const [copied, setCopied] = useState(false);
  const [gistDialogOpen, setGistDialogOpen] = useState(false);
  const [functionCode, setFunctionCode] = useState("");

  const hasNodes = state.nodes.length > 0;
  const hasSession = !!state.sessionId;
  const isLoading = state.loading;

  async function handleShowCode() {
    setLoadingCode(true);
    setCodeDialogOpen(true);
    try {
      const generatedCode = await getCode();
      setCode(generatedCode);
    } finally {
      setLoadingCode(false);
    }
  }

  async function handleCopyCode() {
    try {
      // Try modern clipboard API first
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(code);
      } else {
        // Fallback for non-secure contexts
        const textArea = document.createElement("textarea");
        textArea.value = code;
        textArea.style.position = "fixed";
        textArea.style.left = "-9999px";
        document.body.appendChild(textArea);
        textArea.select();
        document.execCommand("copy");
        document.body.removeChild(textArea);
      }
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch (err) {
      console.error("Failed to copy:", err);
    }
  }

  async function handleSaveAsGist() {
    const generatedCode = await getFunctionCode();
    setFunctionCode(generatedCode);
    setCodeDialogOpen(false);
    setGistDialogOpen(true);
  }

  return (
    <div className="flex items-center gap-2 p-2 border-b bg-card">
      {/* Execute preview */}
      <TooltipProvider>
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              variant="default"
              size="sm"
              onClick={executePreview}
              disabled={!hasSession || !hasNodes || isLoading}
            >
              {isLoading ? (
                <Loader2 className="h-4 w-4 mr-1 animate-spin" />
              ) : (
                <Play className="h-4 w-4 mr-1" />
              )}
              Preview
            </Button>
          </TooltipTrigger>
          <TooltipContent>Execute pipeline preview</TooltipContent>
        </Tooltip>
      </TooltipProvider>

      {/* Operation count */}
      {hasNodes && (
        <Badge variant="secondary" className="text-xs">
          {enabledNodeCount} / {state.nodes.length} ops
        </Badge>
      )}

      <div className="flex-1" />

      {/* Undo */}
      <TooltipProvider>
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              variant="ghost"
              size="icon"
              onClick={undo}
              disabled={!hasSession || isLoading}
              aria-label="Undo"
            >
              <Undo2 className="h-4 w-4" />
            </Button>
          </TooltipTrigger>
          <TooltipContent>Undo last applied operation</TooltipContent>
        </Tooltip>
      </TooltipProvider>

      {/* Reset */}
      <TooltipProvider>
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              variant="ghost"
              size="icon"
              onClick={reset}
              disabled={!hasSession || isLoading}
              aria-label="Reset session"
            >
              <RotateCcw className="h-4 w-4" />
            </Button>
          </TooltipTrigger>
          <TooltipContent>Reset session to original data</TooltipContent>
        </Tooltip>
      </TooltipProvider>

      {/* Clear pipeline */}
      <TooltipProvider>
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              variant="ghost"
              size="icon"
              onClick={clearPipeline}
              disabled={!hasNodes}
              className="text-muted-foreground hover:text-destructive"
              aria-label="Clear all operations"
            >
              <Trash2 className="h-4 w-4" />
            </Button>
          </TooltipTrigger>
          <TooltipContent>Clear all operations</TooltipContent>
        </Tooltip>
      </TooltipProvider>

      <div className="w-px h-6 bg-border mx-1" />

      {/* View code */}
      <Dialog open={codeDialogOpen} onOpenChange={setCodeDialogOpen}>
        <DialogTrigger asChild>
          <Button
            variant="outline"
            size="sm"
            onClick={handleShowCode}
            disabled={!hasSession || !hasNodes}
          >
            <Code className="h-4 w-4 mr-1" />
            Code
          </Button>
        </DialogTrigger>
        <DialogContent className="max-w-2xl max-h-[80vh]">
          <DialogHeader>
            <DialogTitle>Generated Python Code</DialogTitle>
            <DialogDescription>
              {state.engine === "pandas" ? "Pandas" : "Polars"} code that reproduces your pipeline operations
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            <ScrollArea className="h-[400px] rounded-md border bg-muted/30">
              {loadingCode ? (
                <div className="flex items-center justify-center h-full">
                  <Loader2 className="h-6 w-6 animate-spin" />
                </div>
              ) : (
                <pre className="p-4 text-sm font-mono whitespace-pre-wrap">
                  {code}
                </pre>
              )}
            </ScrollArea>
            <div className="flex justify-end gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={handleCopyCode}
                disabled={loadingCode || !code}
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
                onClick={handleSaveAsGist}
                disabled={loadingCode || !code}
              >
                <FileCode className="h-4 w-4 mr-1" />
                Save as Gist
              </Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>

      {/* Save as Gist Dialog */}
      <SaveAsGistDialog
        open={gistDialogOpen}
        onOpenChange={setGistDialogOpen}
        code={functionCode}
        sourceTable={state.sourceTable || ""}
        engine={state.engine}
        operationCount={enabledNodeCount}
      />

      {/* Save */}
      {onSave && (
        <Button
          variant="outline"
          size="sm"
          onClick={onSave}
          disabled={!hasSession || !hasNodes || saving}
        >
          {saving ? (
            <Loader2 className="h-4 w-4 mr-1 animate-spin" />
          ) : (
            <Save className="h-4 w-4 mr-1" />
          )}
          Save
        </Button>
      )}
    </div>
  );
}
