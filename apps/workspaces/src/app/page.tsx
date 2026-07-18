"use client";

import { useCallback, useEffect, useState } from "react";
import { AppShell, TopNav, ThemeToggle } from "@catalyst/ui";
import { ClusterTiles } from "@/components/cluster-tiles";
import { WorkspacesList } from "@/components/workspaces-list";
import { catalystLoginUrl, getSessionToken } from "@/lib/session";

export default function LandingPage() {
  const [authed, setAuthed] = useState<boolean | null>(null);

  useEffect(() => {
    setAuthed(getSessionToken() !== null);
  }, []);

  const onAuthError = useCallback(() => setAuthed(false), []);

  const header = (
    <TopNav
      brand={
        <a href="/" className="flex items-center gap-2 font-semibold">
          <span className="text-primary">Catalyst</span>
          <span className="text-muted-foreground">Workspaces</span>
        </a>
      }
      items={[
        { label: "Workspaces", href: "/", active: true },
        { label: "Containers", href: "/containers" },
        { label: "Packages", href: "/packages" },
        { label: "Storage", href: "/storage" },
      ]}
      right={
        <div className="flex items-center gap-3">
          <a
            href="https://catalyst.atom.splittingatom.io"
            className="text-sm text-muted-foreground hover:text-foreground"
          >
            Data Lake →
          </a>
          <ThemeToggle />
        </div>
      }
    />
  );

  return (
    <AppShell header={header} mainClassName="px-4 py-6 flex-1 overflow-auto">
      <div className="max-w-5xl mx-auto space-y-8">
        {authed === false ? (
          <div className="rounded-lg border bg-card p-8 text-center">
            <h1 className="text-xl font-semibold">Sign in to Catalyst</h1>
            <p className="text-sm text-muted-foreground mt-2">
              Workspaces uses your Catalyst session. Sign in to the Data Lake, then return here.
            </p>
            <a
              href={catalystLoginUrl()}
              className="inline-block mt-4 rounded-md bg-primary text-primary-foreground px-4 py-2 text-sm font-medium"
            >
              Go to sign in
            </a>
          </div>
        ) : (
          <>
            <section>
              <h1 className="text-2xl font-semibold tracking-tight mb-4">Cluster</h1>
              <ClusterTiles onAuthError={onAuthError} />
            </section>
            <WorkspacesList onAuthError={onAuthError} />
          </>
        )}
      </div>
    </AppShell>
  );
}
