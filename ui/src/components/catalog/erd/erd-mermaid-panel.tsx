"use client";

import { useState } from "react";
import { ChevronDown, ChevronRight, Copy, Check } from "lucide-react";
import { Button } from "@/components/ui/button";
import { INTERVALS } from "@/lib/constants";

interface ErdMermaidPanelProps {
  mermaidCode: string;
}

export function ErdMermaidPanel({ mermaidCode }: ErdMermaidPanelProps) {
  const [expanded, setExpanded] = useState(false);
  const [copied, setCopied] = useState(false);

  async function handleCopy() {
    try {
      await navigator.clipboard.writeText(mermaidCode);
      setCopied(true);
      setTimeout(() => setCopied(false), INTERVALS.COPY_FEEDBACK);
    } catch {
      // Clipboard not available
    }
  }

  return (
    <div className="border-t">
      <button
        onClick={() => setExpanded(!expanded)}
        className="flex items-center gap-2 w-full px-3 py-2 text-xs font-medium text-muted-foreground hover:text-foreground"
      >
        {expanded ? (
          <ChevronDown className="h-3.5 w-3.5" />
        ) : (
          <ChevronRight className="h-3.5 w-3.5" />
        )}
        Mermaid Source
      </button>
      {expanded && (
        <div className="px-3 pb-3">
          <div className="relative">
            <Button
              variant="ghost"
              size="icon"
              className="absolute top-1 right-1 h-6 w-6"
              onClick={handleCopy}
              aria-label="Copy Mermaid code"
            >
              {copied ? (
                <Check className="h-3.5 w-3.5 text-green-500" />
              ) : (
                <Copy className="h-3.5 w-3.5" />
              )}
            </Button>
            <pre className="bg-muted rounded-md p-3 text-xs font-mono overflow-auto max-h-48 whitespace-pre-wrap">
              {mermaidCode || "-- No entities on canvas --"}
            </pre>
          </div>
        </div>
      )}
    </div>
  );
}
