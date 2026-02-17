"use client";

import { useState, useMemo } from "react";
import { Edit, Download, Copy, Check, GitBranch } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { INTERVALS } from "@/lib/constants";
import { ErdPreview } from "./erd-preview";
import { ErdEditorDialog } from "./erd-editor-dialog";
import type { ErdLayoutData } from "./erd-types";

interface ErdSectionProps {
  catalogName: string;
  namespaceName: string;
  tables: string[];
  views: string[];
  properties: Record<string, string>;
  onRefresh?: () => void;
}

export function ErdSection({
  catalogName,
  namespaceName,
  tables,
  views,
  properties,
  onRefresh,
}: ErdSectionProps) {
  const [editorOpen, setEditorOpen] = useState(false);
  const [copied, setCopied] = useState(false);

  const mermaidCode = properties.er_diagram || "";
  const layoutJson = properties.er_diagram_layout || "";

  const existingLayout = useMemo<ErdLayoutData | null>(() => {
    if (!layoutJson) return null;
    try {
      return JSON.parse(layoutJson);
    } catch {
      return null;
    }
  }, [layoutJson]);

  const hasDiagram = !!mermaidCode;

  async function handleCopyMermaid() {
    try {
      await navigator.clipboard.writeText(mermaidCode);
      setCopied(true);
      setTimeout(() => setCopied(false), INTERVALS.COPY_FEEDBACK);
    } catch {
      // Clipboard not available
    }
  }

  async function handleDownloadSvg() {
    const container = document.querySelector("[data-erd-preview-svg]");
    const svg = container?.querySelector("svg");
    if (!svg) return;

    const svgData = new XMLSerializer().serializeToString(svg);
    const blob = new Blob([svgData], { type: "image/svg+xml" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `erd-${namespaceName}.svg`;
    a.click();
    URL.revokeObjectURL(url);
  }

  function handleEditorClose(open: boolean) {
    setEditorOpen(open);
    if (!open) {
      onRefresh?.();
    }
  }

  return (
    <div>
      <div className="flex items-center justify-between mb-3">
        <h4 className="font-medium flex items-center gap-2">
          <GitBranch className="h-4 w-4 text-muted-foreground" />
          Entity Relationships
        </h4>
        <div className="flex items-center gap-1">
          {hasDiagram && (
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="ghost" size="sm" className="h-7 text-xs">
                  <Download className="h-3.5 w-3.5 mr-1" />
                  Export
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem onClick={handleCopyMermaid}>
                  {copied ? (
                    <Check className="h-3.5 w-3.5 mr-2 text-green-500" />
                  ) : (
                    <Copy className="h-3.5 w-3.5 mr-2" />
                  )}
                  Copy Mermaid
                </DropdownMenuItem>
                <DropdownMenuItem onClick={handleDownloadSvg}>
                  <Download className="h-3.5 w-3.5 mr-2" />
                  Download SVG
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          )}
          <Button
            variant="ghost"
            size="sm"
            className="h-7 text-xs"
            onClick={() => setEditorOpen(true)}
            disabled={tables.length === 0 && views.length === 0}
          >
            <Edit className="h-3.5 w-3.5 mr-1" />
            {hasDiagram ? "Edit" : "Create ER Diagram"}
          </Button>
        </div>
      </div>

      {hasDiagram ? (
        <div data-erd-preview-svg>
          <ErdPreview mermaidCode={mermaidCode} />
        </div>
      ) : (
        <div className="rounded-md border bg-muted/50 flex items-center justify-center h-24 text-sm text-muted-foreground">
          No entity relationships defined.
        </div>
      )}

      <ErdEditorDialog
        open={editorOpen}
        onOpenChange={handleEditorClose}
        catalogName={catalogName}
        namespaceName={namespaceName}
        tables={tables}
        views={views}
        existingLayout={existingLayout}
      />
    </div>
  );
}
