"use client";

import { useEffect, useRef, useState } from "react";
import { useTheme } from "next-themes";

interface ErdPreviewProps {
  mermaidCode: string;
  height?: number;
}

export function ErdPreview({ mermaidCode, height = 300 }: ErdPreviewProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [svgHtml, setSvgHtml] = useState<string>("");
  const [error, setError] = useState<string | null>(null);
  const { resolvedTheme } = useTheme();
  const renderIdRef = useRef(0);

  useEffect(() => {
    if (!mermaidCode) {
      setSvgHtml("");
      return;
    }

    const renderId = ++renderIdRef.current;

    async function renderMermaid() {
      try {
        // Dynamic import to avoid SSR issues
        const mermaid = (await import("mermaid")).default;
        mermaid.initialize({
          startOnLoad: false,
          theme: resolvedTheme === "dark" || resolvedTheme === "tokyo-night" ? "dark" : "default",
          er: { useMaxWidth: true },
          securityLevel: "strict",
        });

        const { svg } = await mermaid.render(
          `erd-preview-${renderId}`,
          mermaidCode
        );

        // Only update if this is still the latest render
        if (renderId === renderIdRef.current) {
          setSvgHtml(svg);
          setError(null);
        }
      } catch (err) {
        if (renderId === renderIdRef.current) {
          setError(String(err));
          setSvgHtml("");
        }
      }
    }

    renderMermaid();
  }, [mermaidCode, resolvedTheme]);

  if (error) {
    return (
      <div
        className="rounded-md border bg-muted/50 flex items-center justify-center text-xs text-muted-foreground"
        style={{ height }}
      >
        Failed to render diagram
      </div>
    );
  }

  if (!svgHtml) {
    return (
      <div
        className="rounded-md border bg-muted/50 flex items-center justify-center text-xs text-muted-foreground"
        style={{ height }}
      >
        Loading preview...
      </div>
    );
  }

  return (
    <div
      ref={containerRef}
      className="rounded-md border bg-muted/50 overflow-auto"
      style={{ height }}
      dangerouslySetInnerHTML={{ __html: svgHtml }}
    />
  );
}
