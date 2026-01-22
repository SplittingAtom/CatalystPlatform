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
  BookOpen,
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
import { SendToNotebookDialog } from "@/components/notebook/send-to-notebook-dialog";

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
  } = usePipeline();

  const [codeDialogOpen, setCodeDialogOpen] = useState(false);
  const [code, setCode] = useState("");
  const [loadingCode, setLoadingCode] = useState(false);
  const [copied, setCopied] = useState(false);
  const [notebookDialogOpen, setNotebookDialogOpen] = useState(false);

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
    await navigator.clipboard.writeText(code);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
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
          <div className="relative">
            <ScrollArea className="h-[400px] rounded-md border">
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
            <div className="absolute top-2 right-2 flex gap-2">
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
                onClick={() => {
                  setCodeDialogOpen(false);
                  setNotebookDialogOpen(true);
                }}
                disabled={loadingCode || !code}
              >
                <BookOpen className="h-4 w-4 mr-1" />
                Send to Notebook
              </Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>

      {/* Send to Notebook Dialog */}
      <SendToNotebookDialog
        open={notebookDialogOpen}
        onOpenChange={setNotebookDialogOpen}
        code={code}
        sourceModule="wrangling"
        sourceTable={state.sourceTable || undefined}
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
