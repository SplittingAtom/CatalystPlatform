"use client";

import { useEffect, useState } from "react";
import { HardDrive } from "lucide-react";
import { StatusDot } from "@catalyst/ui";
import { SettingsShell } from "@/components/settings-nav";
import { getVolumes, type Volume } from "@/lib/api";

export default function StoragePage() {
  const [rows, setRows] = useState<Volume[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getVolumes().then(setRows).catch((e) => setError((e as Error).message));
  }, []);

  const total = rows?.reduce((s, v) => s + (v.storage_gb || 0), 0) ?? 0;

  return (
    <SettingsShell active="storage">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold flex items-center gap-2">
          <HardDrive className="h-6 w-6 text-primary" /> Storage
        </h1>
        {rows && <span className="text-sm text-muted-foreground">{rows.length} volumes · {total} GiB provisioned</span>}
      </div>
      {error && <p className="text-sm text-status-error">{error}</p>}
      <div className="glow-hover rounded-lg border bg-card p-4">
        {rows === null ? (
          <p className="text-sm text-muted-foreground">Loading…</p>
        ) : rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">No persistent volumes.</p>
        ) : (
          <ul className="divide-y">
            {rows.map((v) => (
              <li key={v.instance} className="flex items-center gap-3 py-2 text-sm">
                <StatusDot status={v.orphaned ? "warning" : v.status === "ready" ? "success" : "neutral"} />
                <span className="font-medium">{v.instance}</span>
                <span className="text-xs text-muted-foreground">{v.status}</span>
                {v.orphaned && <span className="text-xs border rounded px-1.5 text-status-warning">orphaned</span>}
                <span className="ml-auto text-xs text-muted-foreground">{v.storage_gb} GiB</span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </SettingsShell>
  );
}
