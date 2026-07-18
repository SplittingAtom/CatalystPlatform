"use client";

import { useEffect, useState } from "react";
import { Package as PackageIcon } from "lucide-react";
import { SettingsShell } from "@/components/settings-nav";
import { getPackages, type Package } from "@/lib/api";

export default function PackagesPage() {
  const [rows, setRows] = useState<Package[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getPackages().then(setRows).catch((e) => setError((e as Error).message));
  }, []);

  return (
    <SettingsShell active="packages">
      <h1 className="text-2xl font-semibold flex items-center gap-2">
        <PackageIcon className="h-6 w-6 text-primary" /> Packages
      </h1>
      {error && <p className="text-sm text-status-error">{error}</p>}
      <div className="glow-hover rounded-lg border bg-card p-4">
        {rows === null ? (
          <p className="text-sm text-muted-foreground">Loading…</p>
        ) : rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">No package bundles.</p>
        ) : (
          <ul className="divide-y">
            {rows.map((p) => (
              <li key={p.id} className="py-2 text-sm font-medium">{p.name}</li>
            ))}
          </ul>
        )}
      </div>
    </SettingsShell>
  );
}
