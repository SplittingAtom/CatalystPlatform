"use client";

import { useState } from "react";
import { ChevronDown, ChevronRight, AlertCircle, Copy, Check } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { CellOutput as CellOutputType } from "@/types/notebook";

interface CellOutputProps {
  output: CellOutputType;
}

// Render stream output (stdout/stderr)
function StreamOutput({ output }: { output: Extract<CellOutputType, { output_type: "stream" }> }) {
  const isError = output.name === "stderr";

  return (
    <pre
      className={cn(
        "px-4 py-2 text-sm font-mono whitespace-pre-wrap overflow-x-auto",
        isError ? "text-red-400 bg-red-950/20" : "text-foreground"
      )}
    >
      {output.text}
    </pre>
  );
}

// Render execute result or display data
function DataOutput({
  output,
}: {
  output: Extract<CellOutputType, { output_type: "execute_result" | "display_data" }>;
}) {
  const data = output.data;
  const [copied, setCopied] = useState(false);

  const copyToClipboard = (text: string) => {
    navigator.clipboard.writeText(text);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  // Prioritize HTML output for DataFrames
  if (data["text/html"]) {
    return (
      <div className="px-4 py-2 overflow-x-auto">
        <div
          className="notebook-dataframe"
          dangerouslySetInnerHTML={{ __html: data["text/html"] }}
        />
        <style jsx global>{`
          .notebook-dataframe table {
            border-collapse: collapse;
            font-size: 0.875rem;
          }
          .notebook-dataframe th,
          .notebook-dataframe td {
            border: 1px solid hsl(var(--border));
            padding: 0.25rem 0.5rem;
            text-align: left;
          }
          .notebook-dataframe th {
            background: hsl(var(--muted));
            font-weight: 600;
          }
          .notebook-dataframe tr:hover {
            background: hsl(var(--accent));
          }
        `}</style>
      </div>
    );
  }

  // Image output (base64 PNG)
  if (data["image/png"]) {
    return (
      <div className="px-4 py-2">
        <img
          src={`data:image/png;base64,${data["image/png"]}`}
          alt="Output"
          className="max-w-full"
        />
      </div>
    );
  }

  // SVG output
  if (data["image/svg+xml"]) {
    return (
      <div
        className="px-4 py-2"
        dangerouslySetInnerHTML={{ __html: data["image/svg+xml"] }}
      />
    );
  }

  // JSON output
  if (data["application/json"]) {
    const jsonStr = JSON.stringify(data["application/json"], null, 2);
    return (
      <div className="relative">
        <Button
          variant="ghost"
          size="icon"
          className="absolute top-2 right-2 h-6 w-6"
          onClick={() => copyToClipboard(jsonStr)}
        >
          {copied ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
        </Button>
        <pre className="px-4 py-2 text-sm font-mono whitespace-pre-wrap overflow-x-auto bg-muted/50">
          {jsonStr}
        </pre>
      </div>
    );
  }

  // Plain text fallback
  if (data["text/plain"]) {
    return (
      <pre className="px-4 py-2 text-sm font-mono whitespace-pre-wrap overflow-x-auto">
        {data["text/plain"]}
      </pre>
    );
  }

  return null;
}

// Render error output with traceback
function ErrorOutputComponent({
  output,
}: {
  output: Extract<CellOutputType, { output_type: "error" }>;
}) {
  const [expanded, setExpanded] = useState(true);

  // Process ANSI escape codes in traceback
  const processAnsi = (text: string): string => {
    // Remove ANSI escape codes for now - can add proper rendering later
    return text.replace(/\x1b\[[0-9;]*m/g, "");
  };

  return (
    <div className="bg-red-950/20 border-l-4 border-red-500">
      {/* Error header */}
      <button
        className="w-full px-4 py-2 flex items-center gap-2 text-left hover:bg-red-950/30"
        onClick={() => setExpanded(!expanded)}
      >
        {expanded ? (
          <ChevronDown className="h-4 w-4 text-red-400" />
        ) : (
          <ChevronRight className="h-4 w-4 text-red-400" />
        )}
        <AlertCircle className="h-4 w-4 text-red-400" />
        <span className="font-semibold text-red-400">{output.ename}</span>
        <span className="text-red-300">: {output.evalue}</span>
      </button>

      {/* Traceback */}
      {expanded && output.traceback.length > 0 && (
        <pre className="px-4 py-2 text-sm font-mono whitespace-pre-wrap overflow-x-auto text-red-300">
          {output.traceback.map(processAnsi).join("\n")}
        </pre>
      )}
    </div>
  );
}

export function CellOutput({ output }: CellOutputProps) {
  switch (output.output_type) {
    case "stream":
      return <StreamOutput output={output} />;
    case "execute_result":
    case "display_data":
      return <DataOutput output={output} />;
    case "error":
      return <ErrorOutputComponent output={output} />;
    default:
      return null;
  }
}
