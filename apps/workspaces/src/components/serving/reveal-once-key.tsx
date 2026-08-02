"use client";

import { KeyRound, TriangleAlert } from "lucide-react";
import type { MintedServingKey } from "@/lib/api";
import { CopyButton } from "@/components/serving/copy-button";

/**
 * The one place a raw serving API key is ever visible. The server returns the
 * value exactly once (mint or rotate); after this panel is dismissed only the
 * prefix survives.
 */
export function RevealOnceKey({ minted, onDismiss }: {
  minted: MintedServingKey;
  /** Omit to render inline without a dismiss control (wizard success panel). */
  onDismiss?: () => void;
}) {
  return (
    <div className="rounded-md border border-status-warning/50 bg-status-warning/5 p-3 space-y-2">
      <div className="flex items-center gap-2 text-sm font-medium">
        <KeyRound className="h-4 w-4 text-status-warning" />
        API key &ldquo;{minted.name}&rdquo;
        {minted.rotated_from && (
          <span className="text-xs text-muted-foreground font-normal">
            rotated from {minted.rotated_from}
          </span>
        )}
      </div>
      <div className="flex items-center gap-2">
        <code className="flex-1 rounded border bg-background/60 px-2 py-1.5 font-mono text-xs break-all select-all">
          {minted.key}
        </code>
        <CopyButton text={minted.key} title="Copy the key" />
      </div>
      <p className="flex items-center gap-1.5 text-xs text-status-warning">
        <TriangleAlert className="h-3.5 w-3.5 shrink-0" />
        This key is shown exactly once — copy it now. Only the prefix ({minted.prefix}) is stored.
      </p>
      {onDismiss && (
        <button onClick={onDismiss}
          className="rounded-md border px-2.5 py-1 text-xs hover:bg-secondary">
          I saved it — dismiss
        </button>
      )}
    </div>
  );
}
