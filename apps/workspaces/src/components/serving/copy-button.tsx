"use client";

import { useState } from "react";
import { Check, Copy } from "lucide-react";

/**
 * Copy-to-clipboard with the 1.5s "Copied" acknowledgement — same behavior as
 * the Model Gateway page's snippet button, shared here for all serving UI.
 */
export function CopyButton({ text, label = "Copy", title, className }: {
  text: string;
  label?: string;
  title?: string;
  className?: string;
}) {
  const [copied, setCopied] = useState(false);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      /* clipboard unavailable (http, permissions) — leave the button as-is */
    }
  };

  return (
    <button onClick={copy} title={title ?? "Copy"}
      className={className ??
        "inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs hover:bg-secondary"}>
      {copied ? <Check className="h-3.5 w-3.5 text-status-success" /> : <Copy className="h-3.5 w-3.5" />}
      {copied ? "Copied" : label}
    </button>
  );
}
